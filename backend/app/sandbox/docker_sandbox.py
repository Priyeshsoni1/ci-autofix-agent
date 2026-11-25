"""Isolated Docker sandbox.

The agent never touches Docker directly: this module issues a fixed set of
``docker`` CLI commands. In docker-compose the worker talks to a separate
Docker-in-Docker daemon (``DOCKER_HOST=tcp://sandbox-daemon:2375``), so the
host's Docker socket is never mounted anywhere.

Two phases per run, sharing a throwaway named volume:

1. install – network enabled (to download dependencies), time limited
2. test    – ``--network none``, read-only rootfs, all capabilities dropped,
             no-new-privileges, memory/CPU/PID limits, non-root user
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
import uuid
from typing import Any

from app.config import get_settings
from app.sandbox.base import SandboxRequest, SandboxResult, prepare_workspace, tail


async def _run(*args: str, timeout: float) -> tuple[int, str]:
    """Run a command in a worker thread.

    ``subprocess.run`` in a thread works on every event loop. asyncio's own
    subprocess API raises NotImplementedError on Windows when uvicorn runs with
    ``--reload`` (it uses the selector event loop there).
    """
    def _blocking() -> tuple[int, str]:
        try:
            proc = subprocess.run(list(args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 124, f"[timed out after {timeout}s]"
        except OSError as e:
            return 127, f"[could not start {args[0]}: {e}]"
        return proc.returncode or 0, proc.stdout.decode("utf-8", errors="replace")

    return await asyncio.to_thread(_blocking)


async def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        code, _ = await _run("docker", "info", "--format", "{{.ServerVersion}}", timeout=8)
    except Exception:  # noqa: BLE001
        return False
    return code == 0


class DockerSandbox:
    name = "docker"

    def __init__(self) -> None:
        self.s = get_settings()

    def _limits(self) -> list[str]:
        s = self.s
        return ["--memory", s.sandbox_memory, "--memory-swap", s.sandbox_memory, "--cpus", s.sandbox_cpus,
                "--pids-limit", str(s.sandbox_pids_limit), "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges"]

    async def start(self, req: SandboxRequest) -> dict[str, Any]:
        result = await self.run(req)
        return {"state": "completed", "backend": self.name, "result": result.to_dict()}

    async def poll(self, job: dict[str, Any]) -> dict[str, Any]:
        return job

    async def run(self, req: SandboxRequest) -> SandboxResult:
        if not req.repo_root:
            return SandboxResult("error", self.name, req.test_command, output_tail="no repository checkout available")
        s = self.s
        image = s.sandbox_image_node if req.language == "node" else s.sandbox_image_python
        ws = prepare_workspace(req.repo_root, req.changed_files)
        vol = f"sbx-{req.incident_id[:8]}-{uuid.uuid4().hex[:6]}"
        helper = f"{vol}-cp"
        started = time.perf_counter()
        log_parts: list[str] = []
        try:
            await _run("docker", "pull", "-q", image, timeout=300)
            code, out = await _run("docker", "volume", "create", vol, timeout=30)
            if code:
                return SandboxResult("error", self.name, req.test_command, output_tail=out)
            await _run("docker", "create", "--name", helper, "-v", f"{vol}:/workspace", image, "true", timeout=60)
            code, out = await _run("docker", "cp", f"{ws}/.", f"{helper}:/workspace", timeout=120)
            await _run("docker", "rm", "-f", helper, timeout=30)
            if code:
                return SandboxResult("error", self.name, req.test_command, output_tail=out)

            # ---- phase 1: install (network on)
            env_install = ["-e", "PIP_TARGET=/workspace/.sandbox_deps", "-e", "PIP_NO_CACHE_DIR=1",
                           "-e", "npm_config_cache=/tmp/.npm"]
            install_cmd = req.install_command
            if req.language == "python":
                install_cmd = install_cmd.replace("pip install", "pip install --target /workspace/.sandbox_deps", 1)
            code, out = await _run(
                "docker", "run", "--rm", "--network", "bridge", *self._limits(), *env_install,
                "-v", f"{vol}:/workspace", "-w", "/workspace", image, "sh", "-c", install_cmd,
                timeout=s.sandbox_install_timeout,
            )
            log_parts.append(f"$ {install_cmd}\n{out}")
            if code:
                return SandboxResult("error", self.name, req.test_command, exit_code=code, install_ok=False,
                                     duration_s=round(time.perf_counter() - started, 2),
                                     output_tail=tail("\n".join(log_parts)),
                                     details={"phase": "install"})

            # ---- phase 2: tests (no network, read-only, unprivileged)
            user = ["--user", "65534:65534"] if req.language == "python" else []
            code, out = await _run(
                "docker", "run", "--rm", "--network", "none", "--read-only",
                "--tmpfs", "/tmp:rw,size=256m", *self._limits(), *user,
                "-e", "PYTHONPATH=/workspace/.sandbox_deps:/workspace", "-e", "PYTHONDONTWRITEBYTECODE=1",
                "-e", "HOME=/tmp", "-e", "CI=true",
                "-v", f"{vol}:/workspace", "-w", "/workspace", image, "sh", "-c", req.test_command,
                timeout=s.sandbox_test_timeout,
            )
            log_parts.append(f"$ {req.test_command}\n{out}")
            status = "passed" if code == 0 else ("timeout" if code == 124 else "failed")
            return SandboxResult(status, self.name, req.test_command, exit_code=code,
                                 duration_s=round(time.perf_counter() - started, 2),
                                 output_tail=tail("\n".join(log_parts)),
                                 details={"image": image, "network": "none", "read_only": True})
        finally:
            await _run("docker", "rm", "-f", helper, timeout=30)
            await _run("docker", "volume", "rm", "-f", vol, timeout=60)
            shutil.rmtree(ws.parent, ignore_errors=True)
