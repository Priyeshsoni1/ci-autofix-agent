"""Health, configuration, LLM provider status, worker drain and evaluation reports."""

from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import text

from app.agents.runtime import drain
from app.config import get_settings
from app.db import session_scope
from app.llm.router import get_router
from app.llm.types import LLMRequest, Message
from app.queue import get_queue
from app.security import require_api_key, require_worker_token

router = APIRouter(prefix="/api", tags=["system"])

EVAL_REPORT = Path(__file__).resolve().parents[2] / "evals" / "reports" / "latest.json"


@router.get("/health")
async def health():
    s = get_settings()
    db_ok = True
    try:
        async with session_scope() as sess:
            await sess.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "database": db_ok, "queue": getattr(get_queue(), "backend", "?"),
            "auth_required": bool(s.app_api_key), "environment": s.environment, "time": time.time()}


@router.get("/system/config", dependencies=[Depends(require_api_key)])
async def config_summary():
    s = get_settings()
    r = get_router()
    return {
        "app_name": s.app_name,
        "environment": s.environment,
        "serverless": s.is_serverless,
        "database": "postgres" if s.uses_postgres else "sqlite",
        "queue": getattr(get_queue(), "backend", "?"),
        "llm": {"gemini_keys": len(r.gemini), "openrouter_keys": len(r.openrouter),
                "gemini_model": s.gemini_model, "gemini_lite_model": s.gemini_lite_model,
                "gemini_fallback_models": s.gemini_fallback_models, "openrouter_models": s.openrouter_models},
        "github": {"read_token": bool(s.github_read_token), "write_token": bool(s.github_write_token),
                   "webhook_secret": bool(s.github_webhook_secret), "allowed_repos": s.allowed_repo_list},
        "sandbox": {"backend": s.sandbox_backend, "github_repo": s.sandbox_github_repo or None,
                    "image_python": s.sandbox_image_python},
        "agent": {"max_attempts": s.max_attempts, "max_investigation_steps": s.max_investigation_steps,
                  "run_budget_seconds": s.run_budget_seconds},
        "langfuse": s.langfuse_enabled,
    }


@router.get("/system/llm", dependencies=[Depends(require_api_key)])
async def llm_status():
    return get_router().status()


@router.post("/system/llm/ping", dependencies=[Depends(require_api_key)])
async def llm_ping(tier: str = "primary"):
    started = time.perf_counter()
    try:
        resp = await get_router().complete(LLMRequest(
            messages=[Message("user", "Reply with the single word: pong")], tier=tier,  # type: ignore[arg-type]
            purpose="ping", max_output_tokens=64))
        return {"ok": True, "provider": resp.provider, "model": resp.model, "key": resp.key_label,
                "latency_ms": resp.latency_ms, "text": resp.text[:50], "fallback_hops": len(resp.attempts)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:500], "latency_ms": int((time.perf_counter() - started) * 1000)}


@router.post("/worker/drain", dependencies=[Depends(require_worker_token)])
async def worker_drain():
    """Process queued incidents. Called by the GitHub Actions cron / local worker."""
    results = await drain()
    return {"processed": len(results), "results": results, "queue_size": await get_queue().size()}


@router.get("/evals/latest", dependencies=[Depends(require_api_key)])
async def latest_eval():
    if not EVAL_REPORT.exists():
        return {"available": False}
    return {"available": True, **json.loads(EVAL_REPORT.read_text())}
