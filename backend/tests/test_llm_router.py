import pytest

from app.config import Settings
from app.llm.circuit import CircuitBreakerRegistry
from app.llm.router import LLMRouter
from app.llm.types import AllProvidersFailed, LLMError, LLMRequest, Message
from fakes import FakeProvider


def _settings(**kw) -> Settings:
    base = dict(gemini_model="g-flash", gemini_lite_model="g-lite", gemini_fallback_models="",
                openrouter_models="openrouter/free", openrouter_lite_models="openrouter/free")
    base.update(kw)
    return Settings(**base)


def _req(tier="primary") -> LLMRequest:
    return LLMRequest(messages=[Message("user", "hi")], tier=tier, purpose="test")


def _router(gemini, openrouter, **kw) -> LLMRouter:
    return LLMRouter(_settings(**kw), gemini=gemini, openrouter=openrouter,
                     breakers=CircuitBreakerRegistry(failure_threshold=2, cooldown_seconds=60), retry_backoff=0)


async def test_first_gemini_key_used_when_healthy():
    k1, k2 = FakeProvider("gemini", "gemini#1"), FakeProvider("gemini", "gemini#2")
    r = _router([k1, k2], [FakeProvider("openrouter", "openrouter#1")])
    resp = await r.complete(_req())
    assert resp.key_label == "gemini#1" and resp.model == "g-flash"
    assert k2.calls == 0


async def test_rate_limited_key_falls_through_to_second_key():
    k1 = FakeProvider("gemini", "gemini#1", fail_with=LLMError("429", status=429, kind="rate_limit"))
    k2 = FakeProvider("gemini", "gemini#2")
    r = _router([k1, k2], [])
    resp = await r.complete(_req())
    assert resp.key_label == "gemini#2"
    # breaker for key 1 is now open: next request skips it without calling
    await r.complete(_req())
    assert k1.calls == 1


async def test_all_gemini_keys_fail_then_openrouter():
    k1 = FakeProvider("gemini", "gemini#1", fail_with=LLMError("quota", status=429, kind="quota"))
    k2 = FakeProvider("gemini", "gemini#2", fail_with=LLMError("boom", status=500, kind="server"))
    orr = FakeProvider("openrouter", "openrouter#1")
    r = _router([k1, k2], [orr])
    resp = await r.complete(_req())
    assert resp.provider == "openrouter"
    assert k2.calls == 2  # transient error retried once
    assert len(resp.attempts) == 3  # quota, server error, retry


async def test_single_key_configuration_works():
    r = _router([FakeProvider("gemini", "gemini#1")], [])
    assert (await r.complete(_req("lite"))).model == "g-lite"


async def test_auth_error_disables_whole_key():
    k1 = FakeProvider("gemini", "gemini#1", fail_with=LLMError("403", status=403, kind="auth"))
    k2 = FakeProvider("gemini", "gemini#2")
    r = _router([k1, k2], [], gemini_fallback_models="g-other")
    await r.complete(_req())
    k1.fail_with = None
    resp = await r.complete(_req())
    assert resp.key_label == "gemini#2"  # key 1 skipped for every model
    assert k1.calls == 1


async def test_everything_down_raises_controlled_failure():
    bad = LLMError("down", status=503, kind="server")
    r = _router([FakeProvider("gemini", "gemini#1", fail_with=bad)], [FakeProvider("openrouter", "o#1", fail_with=bad)])
    with pytest.raises(AllProvidersFailed):
        await r.complete(_req())


async def test_no_provider_configured():
    with pytest.raises(AllProvidersFailed):
        await _router([], []).complete(_req())


def test_settings_parse_multiple_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY_1", "key-from-numbered-var")
    s = Settings(gemini_api_keys="a, b\nc", gemini_api_key="d")
    assert s.gemini_keys == ["a", "b", "c", "d", "key-from-numbered-var"]


def test_status_lists_candidate_order():
    r = _router([FakeProvider("gemini", "gemini#1"), FakeProvider("gemini", "gemini#2")],
                [FakeProvider("openrouter", "openrouter#1")])
    order = r.status()["order"]
    assert order == ["gemini#1 · g-flash", "gemini#2 · g-flash", "openrouter#1 · openrouter/free"]
