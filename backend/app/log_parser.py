"""Deterministic CI log parsing.

Runs before any LLM call: strips noise, redacts secrets, extracts stack
frames / failing tests / referenced files and cuts the log down to the
windows that matter so the model sees signal, not 50k lines of pip output.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app.security import redact_secrets

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
GHA_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ?", re.MULTILINE)

PY_FRAME = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[\w<>.]+))?')
PYTEST_FAILED = re.compile(r"^(?:FAILED|ERROR)\s+(?P<test>[\w/.\-]+\.py(?:::[^\s]+)*)(?:\s+-\s+(?P<msg>.*))?$",
                           re.MULTILINE)
PYTEST_LOC = re.compile(r"^(?P<path>[\w/.\-]+\.py):(?P<line>\d+):\s*(?P<msg>.*)$", re.MULTILINE)
PY_EXC = re.compile(r"^(?:E\s+)?(?P<type>[A-Z][\w.]*(?:Error|Exception|Exit|Interrupt|Warning)):\s?(?P<msg>.*)$",
                    re.MULTILINE)
JS_FRAME = re.compile(r"at (?:(?P<func>[\w$.<>\[\] ]+) )?\(?(?P<path>[^\s()]+\.[cm]?[jt]sx?):(?P<line>\d+):\d+\)?")
TS_ERR = re.compile(r"(?P<path>[\w/.\-]+\.tsx?)\((?P<line>\d+),\d+\): error (?P<code>TS\d+): (?P<msg>.*)")
GENERIC_LOC = re.compile(r"(?P<path>(?:[\w.\-]+/)*[\w.\-]+\.(?:py|js|jsx|ts|tsx|go|rs|java|rb|php|cs|kt|toml|cfg|"
                         r"ini|json|ya?ml)):(?P<line>\d+)")
JEST_FAIL = re.compile(r"^\s*FAIL\s+(?P<path>\S+\.(?:[cm]?[jt]sx?))", re.MULTILINE)

ERROR_HINTS = re.compile(
    r"(Traceback|Error|error:|ERROR|FAILED|FAIL |Exception|AssertionError|assert |npm ERR!|exit code [1-9]|"
    r"ModuleNotFoundError|ImportError|SyntaxError|TypeError|undefined|cannot find|not found|panic:|"
    r"Process completed with exit code)",
)

NOISE_DIRS = ("site-packages/", "dist-packages/", "/usr/lib/", "/usr/local/lib/", "node_modules/", "<frozen",
              "/opt/hostedtoolcache/", "importlib/")


def clean_log(raw: str, max_chars: int = 400_000) -> str:
    text = raw[-max_chars:] if len(raw) > max_chars else raw
    text = ANSI.sub("", text)
    text = GHA_TIMESTAMP.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return redact_secrets(text)


def _normalise_path(path: str, repo_hint: str | None = None) -> str:
    p = path.replace("\\", "/")
    for marker in ("/home/runner/work/", "/github/workspace/", "/workspace/", "/app/", "/src/"):
        if marker in p:
            rest = p.split(marker, 1)[1]
            # GitHub runner layout: /home/runner/work/<repo>/<repo>/path
            if marker == "/home/runner/work/":
                parts = rest.split("/", 2)
                rest = parts[2] if len(parts) == 3 else rest
            p = rest
            break
    return p.lstrip("./")


def _windows(lines: list[str], max_chars: int, before: int = 6, after: int = 18) -> str:
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if ERROR_HINTS.search(line):
            keep.update(range(max(0, i - before), min(len(lines), i + after)))
    # always keep the tail (summary lines live there)
    keep.update(range(max(0, len(lines) - 40), len(lines)))
    out: list[str] = []
    last = -2
    for i in sorted(keep):
        if i != last + 1:
            out.append("  …")
        out.append(lines[i])
        last = i
    text = "\n".join(out)
    if len(text) > max_chars:
        head = text[: max_chars // 3]
        tail = text[-(2 * max_chars) // 3:]
        text = head + "\n  … [middle of excerpt truncated] …\n" + tail
    return text


def parse_log(raw: str, *, excerpt_chars: int = 14_000) -> dict[str, Any]:
    text = clean_log(raw)
    lines = text.split("\n")

    frames: list[dict[str, Any]] = []
    for m in PY_FRAME.finditer(text):
        frames.append({"path": _normalise_path(m["path"]), "line": int(m["line"]), "func": m["func"], "lang": "python"})
    for m in JS_FRAME.finditer(text):
        frames.append({"path": _normalise_path(m["path"]), "line": int(m["line"]), "func": (m["func"] or "").strip(),
                       "lang": "javascript"})
    for m in TS_ERR.finditer(text):
        frames.append({"path": _normalise_path(m["path"]), "line": int(m["line"]), "func": m["code"], "lang": "typescript"})
    for m in PYTEST_LOC.finditer(text):
        frames.append({"path": _normalise_path(m["path"]), "line": int(m["line"]), "func": None, "lang": "python"})

    project_frames = [f for f in frames if not any(n in f["path"] for n in NOISE_DIRS) and not f["path"].startswith("/")]

    failing_tests = []
    for m in PYTEST_FAILED.finditer(text):
        failing_tests.append({"test": m["test"].strip(), "message": (m["msg"] or "").strip()[:300]})
    for m in JEST_FAIL.finditer(text):
        failing_tests.append({"test": m["path"], "message": ""})

    exceptions = []
    seen = set()
    for m in PY_EXC.finditer(text):
        key = (m["type"], m["msg"][:120])
        if key in seen:
            continue
        seen.add(key)
        exceptions.append({"type": m["type"], "message": m["msg"].strip()[:400]})

    file_counter: Counter[str] = Counter()
    for f in project_frames:
        file_counter[f["path"]] += 2
    for m in GENERIC_LOC.finditer(text):
        p = _normalise_path(m["path"])
        if not any(n in p for n in NOISE_DIRS) and not p.startswith("/"):
            file_counter[p] += 1
    for t in failing_tests:
        file_counter[t["test"].split("::")[0]] += 1

    category = classify(text, exceptions, failing_tests)
    return {
        "category": category,
        "exceptions": exceptions[:15],
        "failing_tests": failing_tests[:30],
        "frames": project_frames[-25:],
        "referenced_files": [p for p, _ in file_counter.most_common(15)],
        "line_count": len(lines),
        "excerpt": _windows(lines, excerpt_chars),
    }


def classify(text: str, exceptions: list[dict], failing_tests: list[dict]) -> str:
    types = {e["type"].split(".")[-1] for e in exceptions}
    low = text.lower()
    if types & {"ModuleNotFoundError", "ImportError"} or "cannot find module" in low:
        return "dependency_or_import"
    if "SyntaxError" in types or "IndentationError" in types or "error ts" in low:
        return "syntax_or_type_error"
    if failing_tests or "AssertionError" in types or "assert" in low and "failed" in low:
        return "test_failure"
    if "npm err" in low or "could not resolve dependencies" in low or "resolutionimpossible" in low:
        return "dependency_or_import"
    if "ruff" in low or "flake8" in low or "eslint" in low or "mypy" in low:
        return "lint"
    if types:
        return "runtime_error"
    if "timed out" in low or "timeout" in low:
        return "timeout_or_flaky"
    return "unknown"
