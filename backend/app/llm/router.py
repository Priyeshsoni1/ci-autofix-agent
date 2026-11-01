"""LLM provider router with multi-key Gemini rotation and OpenRouter fallback.

Order of attempts for a request (each step is skipped while its circuit
breaker is open):

    primary Gemini model on key #1 -> key #2 -> ... -> key #N
    fallback Gemini model ids on key #1 -> ... -> key #N
    OpenRouter free model(s) on each OpenRouter key

* 429 / quota      -> breaker opens for that key+model, move on immediately
* timeout / 5xx    -> one retry with backoff, then move on
* 401 / 403        -> the whole key is disabled for an hour
* 404 model        -> that model id is skipped for a day
* nothing worked   -> ``AllProvidersFailed`` (a controlled failure; the
                      incident is marked retryable instead of crashing)
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from app.config import Settings, get_settings
from app.llm.circuit import CircuitBreakerRegistry
from app.llm.gemini import GeminiProvider
from app.llm.openrouter import OpenRouterProvider
from app.llm.types import AllProvidersFailed, LLMError, LLMRequest, LLMResponse

log = logging.getLogger(__name__)


class Provider(Protocol):
    name: str
    key_label: str

    async def generate(self, req: LLMRequest, model: str, *, default_temp: float,
                       default_max: int) -> LLMResponse: ...


@dataclass
class Candidate:
    provider: Provider
    model: str

    @property
    def breaker_key(self) -> str:
        return f"{self.provider.key_label}|{self.model}"

    @property
    def key_breaker(self) -> str:
        return f"{self.provider.key_label}|*"


Listener = Callable[[dict[str, Any]], Awaitable[None]]

# Listener bound to the current incident run (set by the audit logger).
current_listener: contextvars.ContextVar[Listener | None] = contextvars.ContextVar("llm_listener", default=None)

_GLOBAL_BREAKERS: CircuitBreakerRegistry | None = None


def _breakers(settings: Settings) -> CircuitBreakerRegistry:
    global _GLOBAL_BREAKERS
    if _GLOBAL_BREAKERS is None:
        _GLOBAL_BREAKERS = CircuitBreakerRegistry(
            failure_threshold=settings.circuit_failure_threshold,
            cooldown_seconds=settings.circuit_cooldown_seconds,
        )
    return _GLOBAL_BREAKERS


def mask_key(key: str) -> str:
    if len(key) <= 10:
        return "****"
    return f"{key[:4]}…{key[-4:]}"


def key_fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:8]


class LLMRouter:
    def __init__(self, settings: Settings | None = None, *,
                 gemini: list[Provider] | None = None,
                 openrouter: list[Provider] | None = None,
                 breakers: CircuitBreakerRegistry | None = None,
                 retry_backoff: float = 1.5) -> None:
        self.settings = settings or get_settings()
        s = self.settings
        if gemini is None:
            gemini = [
                GeminiProvider(k, key_label=f"gemini#{i + 1}", base_url=s.gemini_base_url, timeout=s.llm_timeout_seconds)
                for i, k in enumerate(s.gemini_keys)
            ]
        if openrouter is None:
            openrouter = [
                OpenRouterProvider(k, key_label=f"openrouter#{i + 1}", base_url=s.openrouter_base_url,
                                   timeout=s.llm_timeout_seconds)
                for i, k in enumerate(s.openrouter_keys)
            ]
        self.gemini = gemini
        self.openrouter = openrouter
        self.breakers = breakers or _breakers(s)
        self.retry_backoff = retry_backoff

    # ------------------------------------------------------------ candidates
    def candidates(self, tier: str) -> list[Candidate]:
        s = self.settings
        g_models = s.gemini_models_lite if tier == "lite" else s.gemini_models_primary
        o_models = s.openrouter_models_lite if tier == "lite" else s.openrouter_models_primary
        out: list[Candidate] = []
        for model in g_models:
            for p in self.gemini:
                out.append(Candidate(p, model))
        for model in o_models:
            for p in self.openrouter:
                out.append(Candidate(p, model))
        return out

    @property
    def configured(self) -> bool:
        return bool(self.gemini or self.openrouter)

    # --------------------------------------------------------------- calling
    async def complete(self, req: LLMRequest) -> LLMResponse:
        if not self.configured:
            raise AllProvidersFailed("No LLM provider configured. Set GEMINI_API_KEYS and/or OPENROUTER_API_KEY.",
                                     kind="config")
        s = self.settings
        attempts: list[dict[str, Any]] = []
        for cand in self.candidates(req.tier):
            if not self.breakers.allow(cand.key_breaker) or not self.breakers.allow(cand.breaker_key):
                attempts.append({"candidate": cand.breaker_key, "skipped": "circuit_open"})
                continue
            for retry in range(2):
                try:
                    resp = await cand.provider.generate(req, cand.model, default_temp=s.llm_temperature,
                                                        default_max=s.llm_max_output_tokens)
                except LLMError as e:
                    attempts.append({"candidate": cand.breaker_key, "error": str(e)[:200], "kind": e.kind})
                    await self._notify({"event": "llm_error", "provider": cand.provider.name,
                                        "key": cand.provider.key_label, "model": cand.model,
                                        "kind": e.kind, "error": str(e)[:300], "purpose": req.purpose})
                    if e.kind in ("timeout", "server") and retry == 0:
                        await asyncio.sleep(self.retry_backoff)
                        continue
                    self._record_failure(cand, e)
                    break
                except Exception as e:  # defensive: never let a provider bug kill the run
                    log.exception("provider crashed")
                    attempts.append({"candidate": cand.breaker_key, "error": repr(e)[:200], "kind": "crash"})
                    self.breakers.record_failure(cand.breaker_key, repr(e))
                    break
                else:
                    self.breakers.record_success(cand.breaker_key)
                    resp.attempts = attempts
                    await self._notify({"event": "llm_call", "response": resp, "request": req,
                                        "fallback_hops": len(attempts)})
                    return resp
        raise AllProvidersFailed(
            "All LLM providers failed or are cooling down: "
            + "; ".join(f"{a['candidate']}: {a.get('error') or a.get('skipped')}" for a in attempts[-6:]),
            kind="all_failed",
        )

    def _record_failure(self, cand: Candidate, e: LLMError) -> None:
        s = self.settings
        if e.kind == "auth":
            self.breakers.record_failure(cand.key_breaker, str(e), open_for=3600)
        elif e.kind == "quota":
            self.breakers.record_failure(cand.breaker_key, str(e), open_for=s.daily_quota_cooldown_seconds)
        elif e.kind == "rate_limit":
            self.breakers.record_failure(cand.breaker_key, str(e),
                                         open_for=e.retry_after or s.rate_limit_cooldown_seconds)
        elif e.kind == "model_not_found":
            self.breakers.record_failure(cand.breaker_key, str(e), open_for=86400)
        elif e.kind == "bad_request":
            # The request itself may be incompatible with this model; don't
            # punish the key, just try the next candidate.
            self.breakers.get(cand.breaker_key).last_error = str(e)[:300]
        else:
            self.breakers.record_failure(cand.breaker_key, str(e))

    async def _notify(self, event: dict[str, Any]) -> None:
        listener = current_listener.get()
        if listener is None:
            return
        try:
            await listener(event)
        except Exception:  # pragma: no cover - observability must never break the agent
            log.exception("llm listener failed")

    # ---------------------------------------------------------------- status
    def status(self) -> dict[str, Any]:
        snap = self.breakers.snapshot()
        rows = []
        for tier in ("primary", "lite"):
            for c in self.candidates(tier):
                st = snap.get(c.breaker_key) or {"state": "closed", "failures": 0, "successes": 0,
                                                  "total_failures": 0, "open_for_seconds": 0, "last_error": None}
                key_state = snap.get(c.key_breaker)
                if key_state and key_state["state"] == "open":
                    st = {**st, "state": "open", "open_for_seconds": key_state["open_for_seconds"],
                          "last_error": key_state["last_error"]}
                rows.append({"tier": tier, "provider": c.provider.name, "key": c.provider.key_label,
                             "model": c.model, **st})
        return {
            "gemini_keys": len(self.gemini),
            "openrouter_keys": len(self.openrouter),
            "order": [f"{r['key']} · {r['model']}" for r in rows if r["tier"] == "primary"],
            "candidates": rows,
        }


_router: LLMRouter | None = None


def get_router() -> LLMRouter:
    global _router
    if _router is None:
        _router = LLMRouter()
    return _router


def set_router(router: LLMRouter | None) -> None:
    """Used by tests and the eval harness to inject a fake router."""
    global _router
    _router = router
