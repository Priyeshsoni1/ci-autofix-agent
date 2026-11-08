"""Sandbox abstractions shared by all backends."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.repo.local import SKIP_DIRS


@dataclass
class SandboxRequest:
    incident_id: str
    repo_root: str | None  # materialised checkout (docker / local backends)
    repo: str | None  # owner/name (GitHub Actions backend)
    commit_sha: str | None
    changed_files: dict[str, str]  # path -> full new content
    test_command: str
    install_command: str
    language: str = "python"
    attempt: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SandboxResult:
    status: str  # passed | failed | error | timeout | skipped
    backend: str
    command: str
    exit_code: int | None = None
    duration_s: float = 0.0
    output_tail: str = ""
    install_ok: bool = True
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["passed"] = self.passed
        return d


class Sandbox(Protocol):
    name: str

    async def start(self, req: SandboxRequest) -> dict[str, Any]:
        """Return a job dict: {"state": "completed", "result": {...}} or {"state": "pending", ...}."""

    async def poll(self, job: dict[str, Any]) -> dict[str, Any]: ...


def detect_language(files: list[str]) -> str:
    names = {f.split("/")[-1] for f in files}
    py = sum(f.endswith(".py") for f in files)
    js = sum(f.endswith((".js", ".ts", ".tsx", ".jsx", ".mjs")) for f in files)
    if "package.json" in names and js >= py:
        return "node"
    return "python"


def detect_commands(files: list[str], read) -> tuple[str, str, str]:
    """Return (language, install_command, test_command) for a repository."""
    lang = detect_language(files)
    names = set(files)
    if lang == "node":
        install = "npm ci --no-audit --no-fund || npm install --no-audit --no-fund"
        test = "npm test --silent"
        return lang, install, test
    reqs = [f for f in ("requirements.txt", "requirements-dev.txt", "requirements-test.txt", "requirements/dev.txt",
                        "requirements/test.txt") if f in names]
    parts = []
    if reqs:
        parts.append(" ".join(f"-r {r}" for r in reqs))
    if "pyproject.toml" in names or "setup.py" in names:
        py = read("pyproject.toml") or ""
        if "[project]" in py or "setup.py" in names or "[tool.poetry]" in py:
            parts.append(".")
    install = f"pip install --disable-pip-version-check -q {' '.join(parts)} pytest" if parts else \
        "pip install --disable-pip-version-check -q pytest"
    test = "python -m pytest -q -x -p no:cacheprovider"
    return lang, install, test


def prepare_workspace(repo_root: str, changed_files: dict[str, str]) -> Path:
    """Copy the checkout to a temp dir and write the patched files."""
    dest = Path(tempfile.mkdtemp(prefix="sandbox-"))
    src = Path(repo_root)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in SKIP_DIRS}

    shutil.copytree(src, dest / "ws", ignore=_ignore, dirs_exist_ok=True)
    ws = dest / "ws"
    for rel, content in changed_files.items():
        target = (ws / rel).resolve()
        target.relative_to(ws.resolve())  # raises if escaping
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return ws


def tail(text: str, limit: int = 12_000) -> str:
    return text if len(text) <= limit else "… [output truncated]\n" + text[-limit:]
