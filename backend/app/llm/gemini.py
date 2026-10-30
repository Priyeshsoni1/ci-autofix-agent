"""Google Gemini (AI Studio, free tier) provider over plain REST.

Using REST directly keeps the serverless bundle small and lets us rotate API
keys per request.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import httpx

from app.llm.types import LLMError, LLMRequest, LLMResponse, Message, ToolCall, ToolSpec, Usage

# Gemini 3 requires thought signatures on replayed function calls. When a call
# was produced by another provider (after a fallback) we have none, so we use
# the documented dummy value that skips validation.
_DUMMY_SIGNATURE = "skip_thought_signature_validator"

_ALLOWED_SCHEMA_KEYS = {"type", "description", "properties", "required", "items", "enum", "nullable", "format",
                        "minimum", "maximum", "minItems", "maxItems", "anyOf"}


def sanitize_schema(schema: Any) -> Any:
    """Reduce a JSON schema to the OpenAPI subset Gemini accepts."""
    if isinstance(schema, list):
        return [sanitize_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k not in _ALLOWED_SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            out[k] = {pk: sanitize_schema(pv) for pk, pv in v.items()}
        elif k in ("items",):
            out[k] = sanitize_schema(v)
        elif k == "anyOf":
            # Optional[X] -> X (nullable)
            non_null = [s for s in v if not (isinstance(s, dict) and s.get("type") == "null")]
            if len(non_null) == 1:
                inner = sanitize_schema(non_null[0])
                out.update(inner)
                out["nullable"] = True
            else:
                out[k] = sanitize_schema(v)
        elif k == "type" and isinstance(v, list):
            types = [t for t in v if t != "null"]
            out["type"] = types[0] if types else "string"
            if "null" in v:
                out["nullable"] = True
        else:
            out[k] = v
    if out.get("type") == "object" and "properties" not in out:
        out["properties"] = {}
    return out


def _tool_decls(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {"name": t.name, "description": t.description[:1024], "parameters": sanitize_schema(t.parameters)}
        for t in tools
    ]


def to_gemini_contents(messages: list[Message]) -> list[dict[str, Any]]:
    contents: list[dict[str, Any]] = []
    pending_responses: list[dict[str, Any]] = []

    def flush() -> None:
        if pending_responses:
            contents.append({"role": "user", "parts": list(pending_responses)})
            pending_responses.clear()

    for m in messages:
        if m.role == "system":
            continue
        if m.role == "tool":
            part: dict[str, Any] = {
                "functionResponse": {"name": m.name or "tool", "response": {"result": m.content or ""}}
            }
            pending_responses.append(part)
            continue
        flush()
        if m.role == "user":
            contents.append({"role": "user", "parts": [{"text": m.content or ""}]})
        elif m.role == "assistant":
            if m.provider_raw and m.provider_raw.get("provider") == "gemini":
                contents.append({"role": "model", "parts": m.provider_raw["parts"]})
                continue
            parts: list[dict[str, Any]] = []
            if m.content:
                parts.append({"text": m.content})
            for i, tc in enumerate(m.tool_calls):
                p: dict[str, Any] = {"functionCall": {"name": tc.name, "args": tc.arguments}}
                if i == 0:
                    p["thoughtSignature"] = _DUMMY_SIGNATURE
                parts.append(p)
            contents.append({"role": "model", "parts": parts or [{"text": ""}]})
    flush()
    return contents


def classify_http_error(status: int, body: str, headers: httpx.Headers) -> LLMError:
    retry_after = None
    ra = headers.get("retry-after")
    if ra:
        try:
            retry_after = float(ra)
        except ValueError:
            retry_after = None
    low = body.lower()
    if status == 429:
        kind = "quota" if ("per day" in low or "perday" in low or "daily" in low) else "rate_limit"
        return LLMError(f"HTTP 429: {body[:300]}", status=status, retry_after=retry_after, kind=kind)
    if status in (401, 403):
        return LLMError(f"HTTP {status}: {body[:300]}", status=status, kind="auth")
    if status == 404:
        return LLMError(f"HTTP 404: {body[:300]}", status=status, kind="model_not_found")
    if status >= 500:
        return LLMError(f"HTTP {status}: {body[:300]}", status=status, kind="server")
    return LLMError(f"HTTP {status}: {body[:300]}", status=status, kind="bad_request")


class GeminiProvider:
    name = "gemini"

    def __init__(self, api_key: str, *, key_label: str, base_url: str, timeout: float,
                 client: httpx.AsyncClient | None = None) -> None:
        self.api_key = api_key
        self.key_label = key_label
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client

    def _body(self, req: LLMRequest, *, use_json_schema: bool, default_temp: float, default_max: int) -> dict:
        body: dict[str, Any] = {"contents": to_gemini_contents(req.messages)}
        system = req.system or next((m.content for m in req.messages if m.role == "system"), None)
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        gen: dict[str, Any] = {
            "temperature": req.temperature if req.temperature is not None else default_temp,
            "maxOutputTokens": req.max_output_tokens or default_max,
        }
        if req.tools:
            body["tools"] = [{"functionDeclarations": _tool_decls(req.tools)}]
            body["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}
        elif req.json_schema is not None:
            gen["responseMimeType"] = "application/json"
            if use_json_schema:
                gen["responseSchema"] = sanitize_schema(req.json_schema)
        body["generationConfig"] = gen
        return body

    async def generate(self, req: LLMRequest, model: str, *, default_temp: float, default_max: int) -> LLMResponse:
        url = f"{self.base_url}/models/{model}:generateContent"
        headers = {"x-goog-api-key": self.api_key, "content-type": "application/json"}
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        started = time.perf_counter()
        try:
            body = self._body(req, use_json_schema=True, default_temp=default_temp, default_max=default_max)
            try:
                resp = await client.post(url, json=body, headers=headers)
            except httpx.TimeoutException as e:
                raise LLMError(f"timeout: {e}", kind="timeout") from e
            except httpx.HTTPError as e:
                raise LLMError(f"network error: {e}", kind="server") from e
            if resp.status_code == 400 and req.json_schema is not None and "schema" in resp.text.lower():
                # Model rejected the response schema: retry with JSON mode only.
                body = self._body(req, use_json_schema=False, default_temp=default_temp, default_max=default_max)
                resp = await client.post(url, json=body, headers=headers)
            if resp.status_code >= 400:
                raise classify_http_error(resp.status_code, resp.text, resp.headers)
            data = resp.json()
        finally:
            if self._client is None:
                await client.aclose()

        latency = int((time.perf_counter() - started) * 1000)
        candidates = data.get("candidates") or []
        if not candidates:
            feedback = data.get("promptFeedback", {})
            raise LLMError(f"no candidates returned (feedback={feedback})", kind="bad_request")
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        texts: list[str] = []
        calls: list[ToolCall] = []
        for p in parts:
            if "functionCall" in p:
                fc = p["functionCall"]
                calls.append(ToolCall(id=fc.get("id") or f"call_{uuid.uuid4().hex[:10]}", name=fc.get("name", ""),
                                      arguments=fc.get("args") or {}))
            elif "text" in p and not p.get("thought"):
                texts.append(p["text"])
        if not texts and not calls:
            reason = candidates[0].get("finishReason")
            raise LLMError(f"empty response (finishReason={reason})", kind="server")
        um = data.get("usageMetadata") or {}
        usage = Usage(
            input_tokens=int(um.get("promptTokenCount", 0) or 0),
            output_tokens=int((um.get("candidatesTokenCount", 0) or 0) + (um.get("thoughtsTokenCount", 0) or 0)),
        )
        return LLMResponse(
            text="".join(texts).strip(),
            tool_calls=calls,
            usage=usage,
            provider=self.name,
            model=model,
            key_label=self.key_label,
            latency_ms=latency,
            raw_assistant={"provider": "gemini", "parts": parts},
        )
