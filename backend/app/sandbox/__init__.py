"""Sandbox backend selection."""

from __future__ import annotations

from app.config import get_settings
from app.sandbox.base import (Sandbox, SandboxRequest, SandboxResult, detect_commands, detect_language,
                              prepare_workspace)
from app.sandbox.docker_sandbox import DockerSandbox, docker_available
from app.sandbox.github_actions import GitHubActionsSandbox
from app.sandbox.local_trusted import DisabledSandbox, LocalTrustedSandbox

_override: Sandbox | None = None


async def select_sandbox(*, is_github_incident: bool) -> Sandbox:
    if _override is not None:
        return _override
    s = get_settings()
    choice = s.sandbox_backend
    if choice == "docker":
        return DockerSandbox()
    if choice == "github_actions":
        return GitHubActionsSandbox()
    if choice == "local_trusted":
        return LocalTrustedSandbox()
    if choice == "disabled":
        return DisabledSandbox()
    # auto: Docker when a daemon is reachable (local / self-hosted worker),
    # GitHub Actions on serverless when configured, otherwise disabled.
    if not s.is_serverless and await docker_available():
        return DockerSandbox()
    if is_github_incident and s.sandbox_github_repo:
        return GitHubActionsSandbox()
    if s.allow_local_trusted_sandbox and not is_github_incident:
        return LocalTrustedSandbox()
    return DisabledSandbox()


def set_sandbox_override(sb: Sandbox | None) -> None:
    global _override
    _override = sb


__all__ = ["Sandbox", "SandboxRequest", "SandboxResult", "detect_commands", "detect_language", "prepare_workspace",
           "select_sandbox", "set_sandbox_override", "DockerSandbox", "GitHubActionsSandbox", "LocalTrustedSandbox",
           "DisabledSandbox"]
