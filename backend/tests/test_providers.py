import json

import httpx
import pytest

from app.llm.gemini import GeminiProvider, sanitize_schema, to_gemini_contents
from app.llm.openrouter import OpenRouterProvider
from app.llm.types import LLMError, LLMRequest, Message, ToolCall, ToolSpec, parse_json_loose


def test_sanitize_schema_drops_unsupported_keys():
    schema = {"type": "object", "title": "x", "additionalProperties": False,
              "properties": {"a": {"anyOf": [{"type": "string"}, {"type": "null"}], "title": "A"}}}
    out = sanitize_schema(schema)
    assert out == {"type": "object", "properties": {"a": {"type": "string", "nullable": True}}}


def test_gemini_contents_group_function_responses():
    msgs = [Message("user", "go"),
            Message("assistant", None, tool_calls=[ToolCall("1", "a", {}), ToolCall("2", "b", {"x": 1})]),
            Message("tool", "ra", tool_call_id="1", name="a"), Message("tool", "rb", tool_call_id="2", name="b")]
    c = to_gemini_contents(msgs)
    assert [x["role"] for x in c] == ["user", "model", "user"]
    assert c[1]["parts"][0]["thoughtSignature"]  # dummy signature for foreign calls
    assert [p["functionResponse"]["name"] for p in c[2]["parts"]] == ["a", "b"]


def test_parse_json_loose():
    assert parse_json_loose('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_loose('Sure! {"b": [1,2]} done') == {"b": [1, 2]}
    with pytest.raises(ValueError):
        parse_json_loose("no json here")


async def test_gemini_parses_tool_calls_and_usage():
    def handler(request: httpx.Request):
        assert request.headers["x-goog-api-key"] == "k"
        body = json.loads(request.content)
        assert body["tools"][0]["functionDeclarations"][0]["name"] == "repo_read_file"
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"functionCall": {"name": "repo_read_file", "args": {"path": "a.py"}},
                                                   "thoughtSignature": "sig"}]}}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    p = GeminiProvider("k", key_label="gemini#1", base_url="https://x", timeout=5, client=client)
    req = LLMRequest(messages=[Message("user", "hi")],
                     tools=[ToolSpec("repo_read_file", "read", {"type": "object", "properties": {"path": {"type": "string"}}})])
    resp = await p.generate(req, "m", default_temp=0, default_max=100)
    assert resp.tool_calls[0].arguments == {"path": "a.py"}
    assert resp.usage.input_tokens == 10
    assert resp.raw_assistant["parts"][0]["thoughtSignature"] == "sig"


async def test_gemini_429_classified_as_rate_limit():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(429, json={"error": {"message": "Resource exhausted"}}, headers={"retry-after": "7"})))
    p = GeminiProvider("k", key_label="gemini#1", base_url="https://x", timeout=5, client=client)
    with pytest.raises(LLMError) as e:
        await p.generate(LLMRequest(messages=[Message("user", "hi")]), "m", default_temp=0, default_max=10)
    assert e.value.kind == "rate_limit" and e.value.retry_after == 7


async def test_openrouter_tool_calls():
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        assert body["model"] == "openrouter/free"
        return httpx.Response(200, json={"model": "some/free-model", "choices": [{"message": {"content": None, "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "f", "arguments": "{\"q\": \"x\"}"}}]}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    p = OpenRouterProvider("k", key_label="openrouter#1", base_url="https://x", timeout=5, client=client)
    resp = await p.generate(LLMRequest(messages=[Message("user", "hi")], tools=[ToolSpec("f", "d", {"type": "object"})]),
                            "openrouter/free", default_temp=0, default_max=10)
    assert resp.tool_calls[0].arguments == {"q": "x"} and resp.model == "some/free-model"
