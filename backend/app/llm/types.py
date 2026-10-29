"""Provider-agnostic message, tool and response types."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None
    name: str | None = None  # tool name for role == "tool"
    # Opaque provider payload (e.g. Gemini parts carrying thought signatures)
    # replayed verbatim when the same provider sees the conversation again.
    provider_raw: dict[str, Any] | None = None


@dataclass
class LLMRequest:
    messages: list[Message]
    system: str | None = None
    tools: list[ToolSpec] | None = None
    json_schema: dict[str, Any] | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    tier: Literal["primary", "lite"] = "primary"
    purpose: str = "chat"  # label used for audit logs


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    provider: str
    model: str
    key_label: str
    latency_ms: int
    raw_assistant: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def as_message(self) -> Message:
        return Message(
            role="assistant",
            content=self.text or None,
            tool_calls=list(self.tool_calls),
            provider_raw=self.raw_assistant,
        )

    def json(self) -> Any:
        return parse_json_loose(self.text)


class LLMError(Exception):
    """Base error for provider failures."""

    def __init__(self, message: str, *, status: int | None = None, retry_after: float | None = None,
                 kind: str = "error") -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        # kind: rate_limit | quota | auth | timeout | server | bad_request | model_not_found | error
        self.kind = kind


class AllProvidersFailed(LLMError):
    pass


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


def parse_json_loose(text: str) -> Any:
    """Parse JSON from model output that may be wrapped in fences or prose."""
    if text is None:
        raise ValueError("empty response")
    s = text.strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    s2 = _FENCE.sub("", s).strip()
    try:
        return json.loads(s2)
    except json.JSONDecodeError:
        pass
    # find the outermost JSON object/array
    for open_c, close_c in (("{", "}"), ("[", "]")):
        start = s.find(open_c)
        end = s.rfind(close_c)
        if start != -1 and end > start:
            try:
                return json.loads(s[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError(f"model did not return valid JSON: {s[:300]}")
