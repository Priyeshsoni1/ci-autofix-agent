"""Search/replace patch format, validation and unified diff rendering.

The model proposes edits as ``{path, search, replace}`` blocks instead of raw
unified diffs: they are far more reliable to generate, easy to validate, and
we render a proper unified diff ourselves for review and for the PR.
"""

from __future__ import annotations

import difflib
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

FORBIDDEN_PREFIXES = (".git/", ".github/", ".env", "secrets", ".ssh/")
FORBIDDEN_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "credentials.json", ".npmrc", ".pypirc"}
MAX_EDITS = 20
MAX_CHANGED_LINES = 400


@dataclass
class EditResult:
    files: dict[str, str]  # path -> new content
    originals: dict[str, str | None]  # path -> original content (None = new file)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors and bool(self.files)


def validate_path(path: str) -> str | None:
    if not path or not isinstance(path, str):
        return "empty path"
    p = path.replace("\\", "/").strip()
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return f"absolute paths are not allowed: {path}"
    norm = posixpath.normpath(p)
    if norm.startswith("..") or "/../" in f"/{norm}/":
        return f"path escapes the repository: {path}"
    low = norm.lower()
    if any(low.startswith(fp) for fp in FORBIDDEN_PREFIXES) or posixpath.basename(low) in FORBIDDEN_NAMES:
        return f"editing {path} is not allowed by policy (CI config / secrets)"
    return None


def _normalise_ws(s: str) -> str:
    return "\n".join(line.rstrip() for line in s.replace("\r\n", "\n").split("\n"))


def _fuzzy_replace(content: str, search: str, replace: str) -> str | None:
    """Match ignoring trailing whitespace and common indentation drift."""
    lines = content.split("\n")
    s_lines = _normalise_ws(search).strip("\n").split("\n")
    if not s_lines or not any(x.strip() for x in s_lines):
        return None
    target = [x.strip() for x in s_lines]
    n = len(target)
    hits = [i for i in range(len(lines) - n + 1) if [x.strip() for x in lines[i:i + n]] == target]
    if len(hits) != 1:
        return None
    i = hits[0]
    # Map the search block's indentation levels onto the file's real ones so the
    # replacement lands at the right depth even if the model drifted.
    mapping: dict[int, int] = {}
    for s_line, o_line in zip(s_lines, lines[i:i + n]):
        if s_line.strip():
            mapping.setdefault(len(s_line) - len(s_line.lstrip()), len(o_line) - len(o_line.lstrip()))

    def reindent(line: str) -> str:
        if not line.strip() or not mapping:
            return line
        ind = len(line) - len(line.lstrip())
        if ind in mapping:
            new_ind = mapping[ind]
        else:
            lower = [k for k in mapping if k <= ind]
            base = max(lower) if lower else min(mapping)
            new_ind = max(0, mapping[base] + (ind - base))
        return " " * new_ind + line.lstrip()

    r_lines = [reindent(x) for x in replace.strip("\n").split("\n")] if replace.strip() else []
    return "\n".join(lines[:i] + r_lines + lines[i + n:])


def apply_edits(read_file, edits: list[dict[str, Any]]) -> EditResult:
    """Apply edits. ``read_file(path)`` returns the content or None if missing."""
    files: dict[str, str] = {}
    originals: dict[str, str | None] = {}
    errors: list[str] = []
    if not edits:
        return EditResult({}, {}, ["no edits proposed"])
    if len(edits) > MAX_EDITS:
        return EditResult({}, {}, [f"too many edits ({len(edits)} > {MAX_EDITS})"])
    for idx, e in enumerate(edits):
        path = (e.get("path") or "").replace("\\", "/").strip().lstrip("./")
        search = e.get("search") if e.get("search") is not None else ""
        replace = e.get("replace") if e.get("replace") is not None else ""
        err = validate_path(path)
        if err:
            errors.append(f"edit {idx + 1}: {err}")
            continue
        if path not in files:
            original = read_file(path)
            originals[path] = original
            files[path] = original if original is not None else ""
        content = files[path]
        if originals[path] is None and content == "":
            if search.strip():
                errors.append(f"edit {idx + 1}: {path} does not exist (use an empty search to create it)")
                continue
            files[path] = replace
            continue
        if not search:
            errors.append(f"edit {idx + 1}: empty search block for existing file {path}")
            continue
        count = content.count(search)
        if count == 1:
            files[path] = content.replace(search, replace, 1)
        elif count > 1:
            errors.append(f"edit {idx + 1}: search block matches {count} places in {path}; include more context")
        else:
            fuzzy = _fuzzy_replace(content, search, replace)
            if fuzzy is None:
                errors.append(f"edit {idx + 1}: search block not found in {path}")
            else:
                files[path] = fuzzy
    changed = {p: c for p, c in files.items() if c != (originals.get(p) or "") or originals.get(p) is None}
    if not errors and not changed:
        errors.append("edits did not change any file")
    total = sum(diff_stats(originals.get(p) or "", c, p)["changed"] for p, c in changed.items())
    if total > MAX_CHANGED_LINES:
        errors.append(f"patch too large ({total} changed lines > {MAX_CHANGED_LINES})")
    return EditResult(changed, {p: originals.get(p) for p in changed}, errors)


def unified_diff(old: str | None, new: str, path: str) -> str:
    a = (old or "").splitlines(keepends=True)
    b = new.splitlines(keepends=True)
    if a and not a[-1].endswith("\n"):
        a[-1] += "\n"
    if b and not b[-1].endswith("\n"):
        b[-1] += "\n"
    from_file = f"a/{path}" if old is not None else "/dev/null"
    return "".join(difflib.unified_diff(a, b, fromfile=from_file, tofile=f"b/{path}", n=3))


def diff_stats(old: str, new: str, path: str) -> dict[str, int]:
    added = removed = 0
    for line in unified_diff(old, new, path).splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
        elif line.startswith("-") and not line.startswith("---"):
            removed += 1
    return {"added": added, "removed": removed, "changed": added + removed}


def render_patch(result: EditResult) -> dict[str, Any]:
    files = []
    for path, new in result.files.items():
        old = result.originals.get(path)
        st = diff_stats(old or "", new, path)
        files.append({"path": path, "diff": unified_diff(old, new, path), "new_file": old is None, **st})
    return {
        "diff": "".join(f["diff"] for f in files),
        "files": files,
        "additions": sum(f["added"] for f in files),
        "deletions": sum(f["removed"] for f in files),
    }


def touches_tests(paths: list[str]) -> bool:
    return any(re.search(r"(^|/)(tests?|__tests__|spec)/|(_test|\.test|\.spec|test_)[\w.]*$", p) for p in paths)
