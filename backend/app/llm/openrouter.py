"""OpenRouter provider (OpenAI-compatible chat completions, free models)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx

from app.llm.gemini import classify_http_error
from app.llm.types import LLMError, LLMRequest, LLMResponse, Message, ToolCall, Usage


def to_openai_messages(messages: list[Message], system: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        if m.role == "system":
            if not system:
                out.append({"role": "system", "content": m.content or ""})
            continue
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id or "call", "content": m.content or ""})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or ""}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                    for tc in m.tool_calls
                ]
            out.append(msg)
        else:
            out.append({"role": "user", "content": m.content or ""})
    return out


class OpenRouterProvider:
    name = "openrouter"

    def __init__(self, api_key: str, *, key_label: str, base_url: str, timeout: float,
                 client: httpx.AsyncClient | None = None) -> None:
        self.api_key = api_key
        self.key_label = key_label
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client

    async def generate(self, req: LLMRequest, model: str, *, default_temp: float, default_max: int) -> LLMResponse:
        body: dict[str, Any] = {
            "model": model,
            "messages": to_openai_messages(req.messages, req.system),
            "temperature": req.temperature if req.temperature is not None else default_temp,
            "max_tokens": req.max_output_tokens or default_max,
        }
        if req.tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description[:1024],
                                                   "parameters": t.parameters}}
                for t in req.tools
            ]
        elif req.json_schema is not None:
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://github.com/ci-autofix-agent",
            "X-Title": "CI AutoFix Agent",
        }
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        started = time.perf_counter()
        try:
            try:
                resp = await client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
            except httpx.TimeoutException as e:
                raise LLMError(f"timeout: {e}", kind="timeout") from e
            except httpx.HTTPError as e:
                raise LLMError(f"network error: {e}", kind="server") from e
            if resp.status_code == 400 and "response_format" in body:
                body.pop("response_format")
                resp = await client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
            if resp.status_code >= 400:
                raise classify_http_error(resp.status_code, resp.text, resp.headers)
            data = resp.json()
        finally:
            if self._client is None:
                await client.aclose()
        latency = int((time.perf_counter() - started) * 1000)
        if "error" in data and not data.get("choices"):
            err = data["error"]
            raise LLMError(f"openrouter error: {err}", status=err.get("code"), kind="server")
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_raw": fn.get("arguments")}
            calls.append(ToolCall(id=tc.get("id") or f"call_{uuid.uuid4().hex[:10]}", name=fn.get("name", ""),
                                  arguments=args if isinstance(args, dict) else {"value": args}))
        text = msg.get("content") or ""
        if isinstance(text, list):
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        if not text and not calls:
            raise LLMError("empty response", kind="server")
        u = data.get("usage") or {}
        return LLMResponse(
            text=text.strip(),
            tool_calls=calls,
            usage=Usage(int(u.get("prompt_tokens", 0) or 0), int(u.get("completion_tokens", 0) or 0)),
            provider=self.name,
            model=data.get("model") or model,
            key_label=self.key_label,
            latency_ms=latency,
        )
