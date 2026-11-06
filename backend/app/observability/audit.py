"""Audit trail: every node, LLM call, tool call and decision is persisted.

Events are written immediately (one small insert each) so the dashboard can
stream progress while a run slice is still executing.
"""

from __future__ import annotations

import contextvars
import json
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import update

from app.db import AgentEvent, Incident, session_scope
from app.llm.router import current_listener
from app.observability.langfuse import LangfuseClient

log = logging.getLogger(__name__)

current_agent: contextvars.ContextVar[str] = contextvars.ContextVar("current_agent", default="system")


def _clip(value: Any, limit: int = 4000) -> Any:
    """Keep payloads small enough for the audit table."""
    if value is None:
        return None
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + f"… [{len(value) - limit} chars truncated]"
    try:
        s = json.dumps(value, default=str)
    except Exception:
        s = str(value)
    if len(s) <= limit:
        return value
    return {"truncated": True, "preview": s[:limit]}


class AuditLogger:
    def __init__(self, incident_id: str, *, enabled_db: bool = True) -> None:
        self.incident_id = incident_id
        self.enabled_db = enabled_db
        self.langfuse = LangfuseClient()
        self.langfuse.trace(incident_id, "incident-autofix", metadata={"incident_id": incident_id})
        self.counters = {"llm_calls": 0, "tool_calls": 0, "input_tokens": 0, "output_tokens": 0}

    async def event(self, *, kind: str, name: str, agent: str | None = None, status: str = "ok",
                    latency_ms: int | None = None, provider: str | None = None, model: str | None = None,
                    input_tokens: int | None = None, output_tokens: int | None = None,
                    payload: dict[str, Any] | None = None) -> None:
        if not self.enabled_db:
            return
        try:
            async with session_scope() as s:
                s.add(AgentEvent(
                    incident_id=self.incident_id, agent=agent or current_agent.get(), kind=kind, name=name[:200],
                    status=status, latency_ms=latency_ms, provider=provider, model=model,
                    input_tokens=input_tokens, output_tokens=output_tokens, payload=_clip(payload, 8000),
                ))
        except Exception:  # pragma: no cover
            log.exception("failed to write audit event")

    # ------------------------------------------------------------- LLM hook
    async def on_llm_event(self, ev: dict[str, Any]) -> None:
        if ev["event"] == "llm_error":
            await self.event(kind="llm", name=f"{ev['purpose']} (failed)", status="error",
                             provider=ev["provider"], model=ev["model"],
                             payload={"key": ev["key"], "kind": ev["kind"], "error": ev["error"]})
            return
        resp = ev["response"]
        req = ev["request"]
        self.counters["llm_calls"] += 1
        self.counters["input_tokens"] += resp.usage.input_tokens
        self.counters["output_tokens"] += resp.usage.output_tokens
        payload = {
            "key": resp.key_label,
            "fallback_hops": ev.get("fallback_hops", 0),
            "tool_calls": [{"name": t.name, "args": _clip(t.arguments, 500)} for t in resp.tool_calls],
            "output": _clip(resp.text, 3000),
        }
        await self.event(kind="llm", name=req.purpose, provider=resp.provider, model=resp.model,
                         latency_ms=resp.latency_ms, input_tokens=resp.usage.input_tokens,
                         output_tokens=resp.usage.output_tokens, payload=payload)
        end = datetime.now(timezone.utc)
        self.langfuse.generation(
            self.incident_id, req.purpose, model=f"{resp.provider}/{resp.model}",
            input=_clip([m.content for m in req.messages[-3:]], 3000), output=_clip(resp.text, 3000),
            input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
            start=end - timedelta(milliseconds=resp.latency_ms), end=end,
            metadata={"agent": current_agent.get(), "key": resp.key_label},
        )

    async def tool_call(self, name: str, args: dict[str, Any], result: str, latency_ms: int, ok: bool) -> None:
        self.counters["tool_calls"] += 1
        await self.event(kind="tool", name=name, status="ok" if ok else "error", latency_ms=latency_ms,
                         payload={"args": _clip(args, 1000), "result": _clip(result, 2500)})
        end = datetime.now(timezone.utc)
        self.langfuse.span(self.incident_id, f"tool:{name}", input=args, output=_clip(result, 2000),
                           start=end - timedelta(milliseconds=latency_ms), end=end,
                           level="DEFAULT" if ok else "ERROR")

    @asynccontextmanager
    async def node(self, name: str, agent: str):
        token = current_agent.set(agent)
        started = time.perf_counter()
        await self.event(kind="node", name=name, agent=agent, status="started")
        try:
            yield
        except Exception as e:
            await self.event(kind="node", name=name, agent=agent, status="error",
                             latency_ms=int((time.perf_counter() - started) * 1000),
                             payload={"error": str(e)[:1000]})
            raise
        else:
            await self.event(kind="node", name=name, agent=agent, status="completed",
                             latency_ms=int((time.perf_counter() - started) * 1000))
        finally:
            current_agent.reset(token)

    @asynccontextmanager
    async def bind(self):
        """Route LLM router notifications for this task to this logger."""
        token = current_listener.set(self.on_llm_event)
        try:
            yield self
        finally:
            current_listener.reset(token)
            await self.flush_counters()
            await self.langfuse.flush()

    async def flush_counters(self) -> None:
        if not self.enabled_db or not any(self.counters.values()):
            return
        c = self.counters
        try:
            async with session_scope() as s:
                await s.execute(
                    update(Incident).where(Incident.id == self.incident_id).values(
                        llm_calls=Incident.llm_calls + c["llm_calls"],
                        tool_calls=Incident.tool_calls + c["tool_calls"],
                        input_tokens=Incident.input_tokens + c["input_tokens"],
                        output_tokens=Incident.output_tokens + c["output_tokens"],
                    )
                )
        except Exception:  # pragma: no cover
            log.exception("failed to flush counters")
        self.counters = {k: 0 for k in self.counters}
