"""GitHub Actions sandbox – the serverless-friendly option used on Vercel.

Vercel functions cannot run Docker, so tests run on GitHub's ephemeral,
isolated runners instead (free for public repositories). The backend
dispatches ``autofix-sandbox.yml`` with the patched files, then polls the
run in short slices so no single function invocation has to wait for it.
Untrusted repository code never executes on our own infrastructure.
"""

from __future__ import annotations

import base64
import gzip
import json
import time
import uuid
from typing import Any

from app.config import get_settings
from app.repo.github import GitHubClient, GitHubError
from app.sandbox.base import SandboxRequest, SandboxResult, tail

MAX_INPUT_CHARS = 60_000


def encode_files(files: dict[str, str]) -> str:
    raw = json.dumps([{"path": p, "content": c} for p, c in files.items()]).encode()
    return base64.b64encode(gzip.compress(raw, compresslevel=9)).decode()


class GitHubActionsSandbox:
    name = "github_actions"

    def __init__(self) -> None:
        self.s = get_settings()

    def _client(self) -> GitHubClient:
        token = self.s.sandbox_github_token or self.s.github_write_token
        if not token:
            raise GitHubError("SANDBOX_GITHUB_TOKEN (actions:write on the sandbox repo) is not configured")
        return GitHubClient(token, write=True)

    async def start(self, req: SandboxRequest) -> dict[str, Any]:
        s = self.s
        if not s.sandbox_github_repo:
            return self._done(SandboxResult("error", self.name, req.test_command,
                                            output_tail="SANDBOX_GITHUB_REPO is not configured"))
        if not req.repo or not req.commit_sha:
            return self._done(SandboxResult("skipped", self.name, req.test_command,
                                            output_tail="GitHub Actions sandbox needs a GitHub repository incident"))
        payload = encode_files(req.changed_files)
        if len(payload) > MAX_INPUT_CHARS:
            return self._done(SandboxResult("error", self.name, req.test_command,
                                            output_tail="patched files are too large for a workflow_dispatch input"))
        correlation = f"sbx-{req.incident_id[:12]}-a{req.attempt}-{uuid.uuid4().hex[:6]}"
        inputs = {
            "correlation_id": correlation,
            "repository": req.repo,
            "sha": req.commit_sha,
            "files_b64": payload,
            "language": req.language,
            "install_command": req.install_command,
            "test_command": req.test_command,
        }
        try:
            await self._client().dispatch_workflow(s.sandbox_github_repo, s.sandbox_github_workflow,
                                                   s.sandbox_github_ref, inputs)
        except GitHubError as e:
            return self._done(SandboxResult("error", self.name, req.test_command, output_tail=str(e)))
        return {"state": "pending", "backend": self.name, "correlation_id": correlation, "run_id": None,
                "started_at": time.time(), "command": req.test_command}

    async def poll(self, job: dict[str, Any]) -> dict[str, Any]:
        if job.get("state") != "pending":
            return job
        s = self.s
        client = self._client()
        if time.time() - job["started_at"] > s.sandbox_max_wait_seconds:
            return self._done(SandboxResult("timeout", self.name, job["command"],
                                            output_tail="sandbox workflow did not finish in time"))
        try:
            if not job.get("run_id"):
                run = await client.find_run_by_title(s.sandbox_github_repo, s.sandbox_github_workflow,
                                                     job["correlation_id"])
                if not run:
                    return job
                job = {**job, "run_id": run["id"], "run_url": run.get("html_url")}
            else:
                run = (await client._request("GET", f"/repos/{s.sandbox_github_repo}/actions/runs/{job['run_id']}")).json()
            if run.get("status") != "completed":
                return {**job, "run_status": run.get("status")}
            jobs = (await client._request("GET", f"/repos/{s.sandbox_github_repo}/actions/runs/{run['id']}/jobs")).json()
            steps = [st for j in jobs.get("jobs", []) for st in j.get("steps", [])]
            install_failed = any(st["name"].lower().startswith("install") and st.get("conclusion") == "failure"
                                 for st in steps)
            logs = await client.run_jobs_logs(s.sandbox_github_repo, run["id"])
        except GitHubError as e:
            return {**job, "last_error": str(e)[:300]}
        conclusion = run.get("conclusion")
        status = "passed" if conclusion == "success" else ("error" if install_failed else "failed")
        started = run.get("run_started_at") or run.get("created_at")
        return self._done(SandboxResult(
            status, self.name, job["command"], exit_code=0 if status == "passed" else 1,
            duration_s=round(time.time() - job["started_at"], 1), output_tail=tail(logs),
            install_ok=not install_failed,
            details={"run_url": job.get("run_url") or run.get("html_url"), "conclusion": conclusion,
                     "run_started_at": started},
        ))

    def _done(self, result: SandboxResult) -> dict[str, Any]:
        return {"state": "completed", "backend": self.name, "result": result.to_dict()}
