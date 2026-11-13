"""Serverless-friendly execution of the CI AutoFix graph.

Every super-step is checkpointed (``durability="sync"``) to Postgres through
the LangGraph Postgres checkpointer, and the graph runs in *time-boxed slices*
(``RUN_BUDGET_SECONDS``). A slice that runs out of time simply stops between
steps and re-enqueues the incident; the next slice resumes from the last
checkpoint. That is what makes the agent work inside Vercel's function
duration limit, and also gives crash-safe resume everywhere else.
"""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agents.graph import build_graph
from app.agents.nodes import Services
from app.config import get_settings
from app.db import Incident, IncidentStatus, session_scope
from app.llm.router import get_router
from app.llm.types import AllProvidersFailed
from app.observability.audit import AuditLogger
from app.queue import get_queue

log = logging.getLogger(__name__)

_memory_saver = InMemorySaver()
_pg_setup_done = False

STATE_TO_COLUMN = ["log_summary", "plan", "investigation", "root_cause", "patch", "test_result", "verification",
                   "approval", "pr", "attempt", "commit_sha", "test_command", "error"]


@asynccontextmanager
async def checkpointer():
    global _pg_setup_done
    s = get_settings()
    if not s.uses_postgres:
        yield _memory_saver
        return
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    conn = await AsyncConnection.connect(s.checkpoint_url, autocommit=True, prepare_threshold=None,
                                         row_factory=dict_row)
    try:
        saver = AsyncPostgresSaver(conn)
        if not _pg_setup_done:
            await saver.setup()
            _pg_setup_done = True
        yield saver
    finally:
        await conn.close()


def initial_state(inc: Incident, *, local_repo_path: str | None = None, auto_approve: bool = False) -> dict[str, Any]:
    s = get_settings()
    return {
        "incident_id": inc.id, "title": inc.title, "source": inc.source, "repo": inc.repo, "ref": inc.ref,
        "commit_sha": inc.commit_sha, "workflow_run_id": inc.workflow_run_id, "logs": inc.raw_logs or "",
        "test_command": inc.test_command, "local_repo_path": local_repo_path, "auto_approve": auto_approve,
        "max_attempts": s.max_attempts, "attempt": 1, "feedback": [],
    }


async def _sync(incident_id: str, node: str, update: dict[str, Any]) -> None:
    async with session_scope() as s:
        inc = await s.get(Incident, incident_id)
        if inc is None:
            return
        inc.stage = node
        for key in STATE_TO_COLUMN:
            if key in update:
                value = update[key]
                if key == "patch" and isinstance(value, dict):
                    value = {k: v for k, v in value.items() if k != "changed_files"}
                setattr(inc, key, value)
        if node == "parse_logs" and update.get("logs") and not inc.raw_logs:
            inc.raw_logs = update["logs"]
        if update.get("status") in IncidentStatus.TERMINAL:
            inc.status = update["status"]


async def _set(incident_id: str, **fields: Any) -> None:
    async with session_scope() as s:
        inc = await s.get(Incident, incident_id)
        if inc:
            for k, v in fields.items():
                setattr(inc, k, v)


async def run_slice(incident_id: str, *, resume: dict[str, Any] | None = None, budget: float | None = None,
                    local_repo_path: str | None = None, auto_approve: bool = False) -> dict[str, Any]:
    """Advance an incident's graph for at most ``budget`` seconds."""
    s = get_settings()
    budget = budget if budget is not None else s.run_budget_seconds
    queue = get_queue()
    lock = f"incident:{incident_id}"
    if not await queue.acquire_lock(lock, int(budget) + 120):
        return {"incident_id": incident_id, "status": "busy"}
    started = time.monotonic()
    audit = AuditLogger(incident_id)
    try:
        async with session_scope() as sess:
            inc = await sess.get(Incident, incident_id)
            if inc is None:
                return {"incident_id": incident_id, "status": "not_found"}
            if inc.status in IncidentStatus.TERMINAL:
                return {"incident_id": incident_id, "status": inc.status}
            if inc.status == IncidentStatus.AWAITING_APPROVAL and resume is None:
                return {"incident_id": incident_id, "status": inc.status}
            if not inc.thread_id:
                inc.thread_id = inc.id
            thread_id = inc.thread_id
            init = initial_state(inc, local_repo_path=local_repo_path, auto_approve=auto_approve)
            inc.status = IncidentStatus.CREATING_PR if (resume or {}).get("decision") == "approve" else IncidentStatus.RUNNING
            inc.error = None

        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": s.graph_recursion_limit}
        async with audit.bind(), checkpointer() as cp:
            graph = build_graph(Services(router=get_router(), audit=audit, settings=s), cp)
            snapshot = await graph.aget_state(config)
            if resume is not None:
                inp: Any = Command(resume=resume)
            elif not snapshot.values:
                inp = init
                await audit.event(kind="info", name="run started", agent="system",
                                  payload={"thread_id": thread_id, "budget_s": budget})
            else:
                inp = None  # continue from the last checkpoint
                await audit.event(kind="info", name="run resumed from checkpoint", agent="system",
                                  payload={"next": list(snapshot.next)})
            out_of_time = False
            async for chunk in graph.astream(inp, config, stream_mode="updates", durability="sync"):
                for node, update in chunk.items():
                    if node.startswith("__") or not isinstance(update, dict):
                        continue
                    await _sync(incident_id, node, update)
                if time.monotonic() - started > budget:
                    out_of_time = True
                    break
            snapshot = await graph.aget_state(config)

        values = snapshot.values or {}
        if snapshot.interrupts or any(getattr(t, "interrupts", None) for t in snapshot.tasks):
            await _set(incident_id, status=IncidentStatus.AWAITING_APPROVAL, stage="human_approval")
            status = IncidentStatus.AWAITING_APPROVAL
        elif not snapshot.next:
            status = values.get("status") if values.get("status") in IncidentStatus.TERMINAL else IncidentStatus.FAILED
            await _set(incident_id, status=status, stage="finalize", completed_at=datetime.now(timezone.utc),
                       error=values.get("error") if status != IncidentStatus.COMPLETED else None,
                       agent_time_ms=await _agent_time(incident_id))
        else:
            status = IncidentStatus.RUNNING if out_of_time else IncidentStatus.QUEUED
            await _set(incident_id, status=IncidentStatus.QUEUED)
            await queue.enqueue(incident_id)
            status = IncidentStatus.QUEUED
        return {"incident_id": incident_id, "status": status, "elapsed_s": round(time.monotonic() - started, 1)}
    except AllProvidersFailed as e:
        await audit.event(kind="error", name="LLM providers unavailable", status="error", payload={"error": str(e)})
        await _set(incident_id, status=IncidentStatus.FAILED,
                   error=f"LLM providers unavailable (retry later): {str(e)[:500]}")
        return {"incident_id": incident_id, "status": IncidentStatus.FAILED, "retryable": True}
    except Exception as e:  # noqa: BLE001
        log.exception("run slice failed")
        await audit.event(kind="error", name="run failed", status="error", payload={"error": repr(e)[:1500]})
        await _set(incident_id, status=IncidentStatus.FAILED, error=f"{type(e).__name__}: {str(e)[:800]}")
        return {"incident_id": incident_id, "status": IncidentStatus.FAILED, "retryable": True}
    finally:
        await queue.release_lock(lock)


async def _agent_time(incident_id: str) -> int:
    async with session_scope() as s:
        inc = await s.get(Incident, incident_id)
        if not inc or not inc.created_at:
            return 0
        created = inc.created_at if inc.created_at.tzinfo else inc.created_at.replace(tzinfo=timezone.utc)
        return int((datetime.now(timezone.utc) - created).total_seconds() * 1000)


async def can_resume(incident_id: str, thread_id: str) -> bool:
    """True if the thread has pending work (e.g. it crashed mid-way)."""
    async with checkpointer() as cp:
        from app.agents.nodes import Services as _S  # noqa: F401
        tup = await cp.aget_tuple({"configurable": {"thread_id": thread_id}})
        if tup is None:
            return False
        # A finished graph has no pending "next" channel writes; rebuild to check.
        graph = build_graph(Services(router=get_router(), audit=AuditLogger(incident_id, enabled_db=False),
                                     settings=get_settings()), cp)
        snap = await graph.aget_state({"configurable": {"thread_id": thread_id}})
        return bool(snap.next)


async def drain(budget: float | None = None) -> list[dict[str, Any]]:
    """Process queued incidents until the time budget is used (cron / worker entry point)."""
    s = get_settings()
    budget = budget if budget is not None else s.run_budget_seconds
    started = time.monotonic()
    queue = get_queue()
    results = []
    seen: set[str] = set()
    while time.monotonic() - started < budget - 5:
        incident_id = await queue.dequeue()
        if not incident_id:
            break
        if incident_id in seen:  # re-enqueued by its own slice; leave for the next drain
            await queue.enqueue(incident_id)
            break
        seen.add(incident_id)
        remaining = max(10.0, budget - (time.monotonic() - started))
        results.append(await run_slice(incident_id, budget=remaining))
    return results
