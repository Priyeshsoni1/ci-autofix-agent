"""Pydantic request/response models for the API."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class IncidentCreate(BaseModel):
    title: str = Field(default="", max_length=300)
    logs: str = Field(default="", description="Raw CI logs / stack trace")
    repo: str | None = Field(default=None, description="owner/repo")
    ref: str | None = Field(default=None, description="branch, tag or sha")
    workflow_run_id: str | None = Field(default=None, description="GitHub Actions run id or URL")
    test_command: str | None = Field(default=None, max_length=500)
    auto_start: bool = True

    @field_validator("repo")
    @classmethod
    def _repo(cls, v: str | None) -> str | None:
        if not v:
            return None
        v = v.strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
        if not REPO_RE.match(v):
            raise ValueError("repo must look like owner/name")
        return v

    @field_validator("workflow_run_id")
    @classmethod
    def _run(cls, v: str | None) -> str | None:
        if not v:
            return None
        m = re.search(r"/actions/runs/(\d+)", v)
        if m:
            return m.group(1)
        v = v.strip()
        if not v.isdigit():
            raise ValueError("workflow_run_id must be a run id or a GitHub Actions run URL")
        return v


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str = Field(default="", max_length=2000)
    reviewer: str = Field(default="reviewer", max_length=100)


class EventOut(BaseModel):
    id: int
    incident_id: str
    ts: datetime
    agent: str
    kind: str
    name: str
    status: str
    latency_ms: int | None = None
    provider: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    payload: dict[str, Any] | None = None

    model_config = {"from_attributes": True}


class IncidentSummary(BaseModel):
    id: str
    number: int = 0
    title: str
    source: str
    repo: str | None
    ref: str | None
    status: str
    stage: str
    attempt: int
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    category: str | None = None
    root_cause: str | None = None
    pr_url: str | None = None
    tests: str | None = None
    llm_calls: int = 0
    tool_calls: int = 0
    tokens: int = 0
    commit_sha: str | None = None
    confidence: float | None = None
    agent_time_ms: int = 0
    pr_number: int | None = None


class IncidentDetail(BaseModel):
    id: str
    number: int = 0
    title: str
    source: str
    repo: str | None
    ref: str | None
    commit_sha: str | None
    workflow_run_id: str | None
    test_command: str | None
    status: str
    stage: str
    attempt: int
    error: str | None
    log_summary: dict[str, Any] | None
    plan: dict[str, Any] | None
    investigation: dict[str, Any] | None
    root_cause: dict[str, Any] | None
    patch: dict[str, Any] | None
    test_result: dict[str, Any] | None
    verification: dict[str, Any] | None
    approval: dict[str, Any] | None
    pr: dict[str, Any] | None
    llm_calls: int
    tool_calls: int
    input_tokens: int
    output_tokens: int
    agent_time_ms: int
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    logs_preview: str
    logs_length: int

    model_config = {"from_attributes": True}


class ActivityOut(EventOut):
    incident_number: int
    incident_title: str
