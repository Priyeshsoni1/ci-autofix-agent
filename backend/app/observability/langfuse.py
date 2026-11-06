"""Minimal Langfuse client using the public ingestion API.

The official SDK pulls in OpenTelemetry; this ~80 line client keeps the
serverless bundle small. Everything is best-effort: failures are swallowed.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LangfuseClient:
    def __init__(self) -> None:
        s = get_settings()
        self.enabled = s.langfuse_enabled
        self.host = s.langfuse_host.rstrip("/")
        self.auth = (s.langfuse_public_key, s.langfuse_secret_key)
        self._batch: list[dict[str, Any]] = []

    def trace(self, trace_id: str, name: str, metadata: dict[str, Any] | None = None,
              input: Any = None) -> None:
        if not self.enabled:
            return
        self._batch.append({
            "id": uuid.uuid4().hex, "type": "trace-create", "timestamp": _now(),
            "body": {"id": trace_id, "name": name, "metadata": metadata or {}, "input": input,
                     "tags": ["ci-autofix-agent"]},
        })

    def generation(self, trace_id: str, name: str, *, model: str, input: Any, output: Any,
                   input_tokens: int, output_tokens: int, start: datetime, end: datetime,
                   metadata: dict[str, Any] | None = None, level: str = "DEFAULT") -> None:
        if not self.enabled:
            return
        self._batch.append({
            "id": uuid.uuid4().hex, "type": "generation-create", "timestamp": _now(),
            "body": {"id": uuid.uuid4().hex, "traceId": trace_id, "name": name, "model": model,
                     "input": input, "output": output, "startTime": start.isoformat(),
                     "endTime": end.isoformat(), "level": level, "metadata": metadata or {},
                     "usage": {"input": input_tokens, "output": output_tokens, "unit": "TOKENS"}},
        })

    def span(self, trace_id: str, name: str, *, input: Any, output: Any, start: datetime, end: datetime,
             metadata: dict[str, Any] | None = None, level: str = "DEFAULT") -> None:
        if not self.enabled:
            return
        self._batch.append({
            "id": uuid.uuid4().hex, "type": "span-create", "timestamp": _now(),
            "body": {"id": uuid.uuid4().hex, "traceId": trace_id, "name": name, "input": input,
                     "output": output, "startTime": start.isoformat(), "endTime": end.isoformat(),
                     "level": level, "metadata": metadata or {}},
        })

    async def flush(self) -> None:
        if not self.enabled or not self._batch:
            return
        batch, self._batch = self._batch, []
        try:
            async with httpx.AsyncClient(timeout=8) as client:
                await client.post(f"{self.host}/api/public/ingestion", json={"batch": batch}, auth=self.auth)
        except Exception as e:  # pragma: no cover
            log.warning("langfuse flush failed: %s", e)
