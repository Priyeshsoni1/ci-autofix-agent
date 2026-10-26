"""Database models: incidents and the agent audit trail."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class IncidentStatus:
    QUEUED = "queued"
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    CREATING_PR = "creating_pr"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"

    ACTIVE = {QUEUED, RUNNING, CREATING_PR}
    TERMINAL = {COMPLETED, REJECTED, FAILED}


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    number: Mapped[int] = mapped_column(Integer, default=0, index=True)  # human friendly INC-0001
    title: Mapped[str] = mapped_column(String(300))
    source: Mapped[str] = mapped_column(String(32), default="manual")  # manual | github_webhook | github_run | local
    repo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workflow_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    test_command: Mapped[str | None] = mapped_column(String(500), nullable=True)
    raw_logs: Mapped[str] = mapped_column(Text, default="")

    status: Mapped[str] = mapped_column(String(32), default=IncidentStatus.QUEUED, index=True)
    stage: Mapped[str] = mapped_column(String(64), default="received")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True)  # LangGraph checkpoint thread
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    log_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    investigation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    root_cause: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    patch: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    test_result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    approval: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    pr: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    tool_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    agent_time_ms: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    events: Mapped[list["AgentEvent"]] = relationship(
        back_populates="incident", cascade="all, delete-orphan", order_by="AgentEvent.id"
    )


class AgentEvent(Base):
    """Append-only audit log of everything the agents did."""

    __tablename__ = "agent_events"
    __table_args__ = (Index("ix_agent_events_incident_id_id", "incident_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    agent: Mapped[str] = mapped_column(String(64))  # planner | investigator | patcher | verifier | system | human
    kind: Mapped[str] = mapped_column(String(32))  # node | llm | tool | decision | error | info
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(32), default="ok")
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    incident: Mapped[Incident] = relationship(back_populates="events")
