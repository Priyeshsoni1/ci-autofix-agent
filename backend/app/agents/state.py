"""LangGraph state shared by all agents (plain JSON-serialisable dicts)."""

from __future__ import annotations

from typing import Any, TypedDict


class AutoFixState(TypedDict, total=False):
    # identity / inputs
    incident_id: str
    title: str
    source: str
    repo: str | None
    ref: str | None
    commit_sha: str | None
    workflow_run_id: str | None
    local_repo_path: str | None  # evaluation fixtures only
    logs: str
    test_command: str | None
    install_command: str | None
    language: str | None
    auto_approve: bool  # evaluation harness only – never settable through the API
    max_attempts: int

    # agent outputs
    parsed: dict[str, Any]
    log_summary: dict[str, Any]
    plan: dict[str, Any]
    investigation: dict[str, Any]
    root_cause: dict[str, Any]
    patch: dict[str, Any] | None
    sandbox_job: dict[str, Any] | None
    test_result: dict[str, Any] | None
    verification: dict[str, Any] | None
    approval: dict[str, Any] | None
    pr: dict[str, Any] | None

    # control
    attempt: int
    feedback: list[dict[str, Any]]
    status: str
    error: str | None
    outcome: str | None
