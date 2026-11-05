"""GitHub REST client.

Two clients are created from two different tokens:

* ``GitHubClient.reader()`` – used during investigation. Read-only token,
  only read methods are exercised.
* ``GitHubClient.writer()`` – only constructed by the PR node *after* a human
  approved the patch. Never merges.
"""

from __future__ import annotations

import base64
import io
import logging
import shutil
import tarfile
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


class GitHubError(Exception):
    pass


class GitHubClient:
    def __init__(self, token: str | None, *, write: bool = False) -> None:
        self.token = token or ""
        self.write = write
        self.base = get_settings().github_api_url.rstrip("/")

    @classmethod
    def reader(cls) -> "GitHubClient":
        s = get_settings()
        return cls(s.github_read_token or None, write=False)

    @classmethod
    def writer(cls) -> "GitHubClient":
        s = get_settings()
        if not s.github_write_token:
            raise GitHubError("GITHUB_WRITE_TOKEN is not configured")
        return cls(s.github_write_token, write=True)

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
             "User-Agent": "ci-autofix-agent"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    async def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        if method not in ("GET", "HEAD") and not self.write:
            raise GitHubError("write operation attempted with the read-only GitHub client")
        url = path if path.startswith("http") else f"{self.base}{path}"
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            resp = await client.request(method, url, headers=self._headers(), **kw)
        if resp.status_code >= 400:
            raise GitHubError(f"GitHub {method} {path} -> {resp.status_code}: {resp.text[:300]}")
        return resp

    # ----------------------------------------------------------------- reads
    async def get_repo(self, repo: str) -> dict[str, Any]:
        return (await self._request("GET", f"/repos/{repo}")).json()

    async def resolve_sha(self, repo: str, ref: str) -> str:
        data = (await self._request("GET", f"/repos/{repo}/commits/{ref}")).json()
        return data["sha"]

    async def recent_commits(self, repo: str, ref: str, limit: int = 10) -> list[dict[str, Any]]:
        data = (await self._request("GET", f"/repos/{repo}/commits", params={"sha": ref, "per_page": limit})).json()
        return [{"sha": c["sha"][:10], "message": c["commit"]["message"].split("\n")[0][:160],
                 "author": (c["commit"].get("author") or {}).get("name"), "date": (c["commit"].get("author") or {}).get("date")}
                for c in data]

    async def commit_diff(self, repo: str, sha: str, max_chars: int = 12_000) -> str:
        data = (await self._request("GET", f"/repos/{repo}/commits/{sha}")).json()
        parts = [f"commit {data['sha'][:10]}: {data['commit']['message'][:300]}"]
        for f in data.get("files", [])[:30]:
            parts.append(f"--- {f['filename']} ({f['status']}, +{f.get('additions', 0)} -{f.get('deletions', 0)})")
            if f.get("patch"):
                parts.append(f["patch"][:3000])
        return "\n".join(parts)[:max_chars]

    async def workflow_run(self, repo: str, run_id: str | int) -> dict[str, Any]:
        return (await self._request("GET", f"/repos/{repo}/actions/runs/{run_id}")).json()

    async def failed_job_logs(self, repo: str, run_id: str | int, max_chars: int = 200_000) -> str:
        jobs = (await self._request("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs",
                                    params={"per_page": 50})).json().get("jobs", [])
        failed = [j for j in jobs if j.get("conclusion") in ("failure", "timed_out", "cancelled")] or jobs
        chunks = []
        for job in failed[:4]:
            try:
                text = (await self._request("GET", f"/repos/{repo}/actions/jobs/{job['id']}/logs")).text
            except GitHubError as e:
                text = f"[could not fetch logs: {e}]"
            failed_steps = [s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"]
            chunks.append(f"===== job: {job['name']} (conclusion={job.get('conclusion')}, failed steps={failed_steps}) =====\n{text}")
        return "\n\n".join(chunks)[-max_chars:]

    async def file_content(self, repo: str, path: str, ref: str) -> tuple[str, str] | None:
        try:
            data = (await self._request("GET", f"/repos/{repo}/contents/{path}", params={"ref": ref})).json()
        except GitHubError as e:
            if "404" in str(e):
                return None
            raise
        return base64.b64decode(data["content"]).decode("utf-8", errors="replace"), data["sha"]

    async def download_repo(self, repo: str, sha: str) -> Path:
        """Download and safely extract the tarball for ``repo@sha`` into /tmp (cached)."""
        s = get_settings()
        dest = Path(tempfile.gettempdir()) / "autofix-repos" / f"{repo.replace('/', '__')}__{sha[:12]}"
        if (dest / ".complete").exists():
            return dest
        resp = await self._request("GET", f"/repos/{repo}/tarball/{sha}")
        if len(resp.content) > s.max_repo_download_mb * 1024 * 1024:
            raise GitHubError(f"repository archive exceeds {s.max_repo_download_mb} MB")
        if dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(resp.content), mode="r:gz") as tar:
            members = tar.getmembers()
            prefix = members[0].name.split("/")[0] + "/" if members else ""
            for m in members:
                if not m.name.startswith(prefix) or m.name == prefix.rstrip("/"):
                    continue
                m.name = m.name[len(prefix):]
                if not m.name:
                    continue
                tar.extract(m, dest, filter="data")
        (dest / ".complete").write_text(sha)
        return dest

    # ---------------------------------------------------------------- writes
    async def create_branch(self, repo: str, branch: str, from_sha: str) -> None:
        try:
            await self._request("POST", f"/repos/{repo}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": from_sha})
        except GitHubError as e:
            if "Reference already exists" not in str(e):
                raise
            await self._request("PATCH", f"/repos/{repo}/git/refs/heads/{branch}", json={"sha": from_sha, "force": True})

    async def put_file(self, repo: str, branch: str, path: str, content: str, message: str,
                       sha: str | None) -> None:
        body: dict[str, Any] = {"message": message, "branch": branch,
                                "content": base64.b64encode(content.encode()).decode()}
        if sha:
            body["sha"] = sha
        await self._request("PUT", f"/repos/{repo}/contents/{path}", json=body)

    async def open_pull_request(self, repo: str, *, head: str, base: str, title: str, body: str,
                                draft: bool = False) -> dict[str, Any]:
        data = (await self._request("POST", f"/repos/{repo}/pulls",
                                    json={"title": title, "head": head, "base": base, "body": body,
                                          "draft": draft, "maintainer_can_modify": True})).json()
        return {"url": data["html_url"], "number": data["number"], "branch": head, "base": base}

    # ---------------------------------------------------- sandbox (Actions)
    async def dispatch_workflow(self, repo: str, workflow: str, ref: str, inputs: dict[str, str]) -> None:
        await self._request("POST", f"/repos/{repo}/actions/workflows/{workflow}/dispatches",
                            json={"ref": ref, "inputs": inputs})

    async def find_run_by_title(self, repo: str, workflow: str, title: str) -> dict[str, Any] | None:
        data = (await self._request("GET", f"/repos/{repo}/actions/workflows/{workflow}/runs",
                                    params={"event": "workflow_dispatch", "per_page": 30})).json()
        for run in data.get("workflow_runs", []):
            if run.get("display_title") == title or run.get("name") == title:
                return run
        return None

    async def run_jobs_logs(self, repo: str, run_id: int, max_chars: int = 30_000) -> str:
        jobs = (await self._request("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs")).json().get("jobs", [])
        out = []
        for j in jobs:
            try:
                out.append((await self._request("GET", f"/repos/{repo}/actions/jobs/{j['id']}/logs")).text)
            except GitHubError as e:
                out.append(f"[logs unavailable: {e}]")
        return "\n".join(out)[-max_chars:]
