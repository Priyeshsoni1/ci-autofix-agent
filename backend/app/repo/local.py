"""Read-only access to a materialised repository checkout on disk."""

from __future__ import annotations

import fnmatch
import os
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist",
             "build", ".next", ".tox", ".idea", ".vscode", "coverage", ".ruff_cache", ".sandbox_deps"}
BINARY_EXT = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".tar", ".woff", ".woff2", ".ttf",
              ".so", ".dll", ".exe", ".bin", ".pyc", ".lock", ".mp4", ".mp3", ".webp", ".jar", ".class"}
MAX_FILE_BYTES = 400_000


class LocalRepo:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _safe(self, rel: str) -> Path | None:
        p = (self.root / rel.lstrip("/")).resolve()
        try:
            p.relative_to(self.root)
        except ValueError:
            return None
        return p

    def iter_files(self) -> list[str]:
        out: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".") or d == ".github")
            for f in sorted(filenames):
                full = Path(dirpath) / f
                if full.suffix.lower() in BINARY_EXT:
                    continue
                out.append(str(full.relative_to(self.root)).replace(os.sep, "/"))
            if len(out) > 20_000:
                break
        return out

    def list_files(self, pattern: str = "*", limit: int = 400) -> list[str]:
        files = self.iter_files()
        if pattern and pattern != "*":
            files = [f for f in files if fnmatch.fnmatch(f, pattern) or fnmatch.fnmatch(os.path.basename(f), pattern)
                     or f.startswith(pattern.rstrip("*"))]
        return files[:limit]

    def tree(self, max_entries: int = 300) -> str:
        files = self.iter_files()
        shown = files[:max_entries]
        extra = len(files) - len(shown)
        return "\n".join(shown) + (f"\n… and {extra} more files" if extra > 0 else "")

    def read(self, rel: str) -> str | None:
        p = self._safe(rel)
        if p is None or not p.is_file():
            return None
        if p.stat().st_size > MAX_FILE_BYTES:
            return p.read_bytes()[:MAX_FILE_BYTES].decode("utf-8", errors="replace") + "\n… [file truncated]"
        return p.read_text(encoding="utf-8", errors="replace")

    def read_lines(self, rel: str, start: int = 1, end: int | None = None) -> str | None:
        content = self.read(rel)
        if content is None:
            return None
        lines = content.split("\n")
        start = max(1, start)
        end = min(len(lines), end or start + 199)
        width = len(str(end))
        body = "\n".join(f"{i:>{width}} | {lines[i - 1]}" for i in range(start, end + 1))
        return f"{rel} (lines {start}-{end} of {len(lines)})\n{body}"

    def search(self, query: str, *, glob: str | None = None, regex: bool = False, limit: int = 60) -> list[dict]:
        try:
            pat = re.compile(query if regex else re.escape(query), re.IGNORECASE)
        except re.error as e:
            raise ValueError(f"invalid regex: {e}") from e
        hits: list[dict] = []
        for rel in self.iter_files():
            if glob and not (fnmatch.fnmatch(rel, glob) or fnmatch.fnmatch(os.path.basename(rel), glob)):
                continue
            content = self.read(rel)
            if content is None:
                continue
            for n, line in enumerate(content.split("\n"), 1):
                if pat.search(line):
                    hits.append({"path": rel, "line": n, "text": line.strip()[:200]})
                    if len(hits) >= limit:
                        return hits
        return hits
