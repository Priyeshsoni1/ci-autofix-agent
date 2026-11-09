"""Subprocess runner for *trusted* code only (the bundled evaluation fixtures).

Disabled unless ALLOW_LOCAL_TRUSTED_SANDBOX=true, and refuses anything that
is not a local evaluation scenario. Real incidents always go to Docker or
GitHub Actions.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import time
from typing import Any

from app.config import get_settings
from app.sandbox.base import SandboxRequest, SandboxResult, prepare_workspace, tail


class LocalTrustedSandbox:
    name = "local_trusted"

    async def start(self, req: SandboxRequest) -> dict[str, Any]:
        return {"state": "completed", "backend": self.name, "result": (await self.run(req)).to_dict()}

    async def poll(self, job: dict[str, Any]) -> dict[str, Any]:
        return job

    async def run(self, req: SandboxRequest) -> SandboxResult:
        s = get_settings()
        if not s.allow_local_trusted_sandbox or req.repo is not None or not req.repo_root:
            return SandboxResult("error", self.name, req.test_command,
                                 output_tail="local_trusted sandbox is only allowed for evaluation fixtures")
        ws = prepare_workspace(req.repo_root, req.changed_files)
        cmd = req.test_command.replace("python ", f"{sys.executable} ", 1)
        started = time.perf_counter()
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(ws),
               "PYTHONPATH": str(ws)}
        try:
            proc = await asyncio.create_subprocess_shell(cmd, cwd=ws, env=env, stdout=asyncio.subprocess.PIPE,
                                                         stderr=asyncio.subprocess.STDOUT)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), timeout=s.sandbox_test_timeout)
                code = proc.returncode or 0
                text = out.decode(errors="replace")
            except asyncio.TimeoutError:
                proc.kill()
                code, text = 124, "[timed out]"
        finally:
            shutil.rmtree(ws.parent, ignore_errors=True)
        status = "passed" if code == 0 else ("timeout" if code == 124 else "failed")
        return SandboxResult(status, self.name, req.test_command, exit_code=code,
                             duration_s=round(time.perf_counter() - started, 2), output_tail=tail(text))


class DisabledSandbox:
    name = "disabled"

    async def start(self, req: SandboxRequest) -> dict[str, Any]:
        r = SandboxResult("skipped", self.name, req.test_command,
                          output_tail="Sandbox disabled: the patch was NOT executed. Review carefully.")
        return {"state": "completed", "backend": self.name, "result": r.to_dict()}

    async def poll(self, job: dict[str, Any]) -> dict[str, Any]:
        return job
