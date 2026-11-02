"""Deterministic fake LLM providers for tests."""

from __future__ import annotations

import json
from collections.abc import Callable

from app.llm.types import LLMError, LLMRequest, LLMResponse, ToolCall, Usage


class FakeProvider:
    def __init__(self, name: str, key_label: str, script: Callable[[LLMRequest, str], LLMResponse | Exception] | None = None,
                 fail_with: LLMError | None = None) -> None:
        self.name = name
        self.key_label = key_label
        self.script = script
        self.fail_with = fail_with
        self.calls = 0

    async def generate(self, req: LLMRequest, model: str, *, default_temp: float, default_max: int) -> LLMResponse:
        self.calls += 1
        if self.fail_with:
            raise self.fail_with
        if self.script is None:
            return reply(self, model, text="pong")
        out = self.script(req, model)
        if isinstance(out, Exception):
            raise out
        out.provider, out.key_label, out.model = self.name, self.key_label, model
        return out


def reply(provider=None, model: str = "fake", *, text: str = "", tool_calls: list[ToolCall] | None = None) -> LLMResponse:
    return LLMResponse(text=text, tool_calls=tool_calls or [], usage=Usage(100, 20),
                       provider=getattr(provider, "name", "fake"), model=model,
                       key_label=getattr(provider, "key_label", "fake#1"), latency_ms=5)


def autofix_script(req: LLMRequest, model: str) -> LLMResponse:
    """Plays the role of every agent for the calc fixture repository."""
    p = req.purpose
    if p == "log_triage":
        return reply(text=json.dumps({"summary": "test_mean fails: mean([2,4,6]) returned 6.0", "category": "test_failure",
                                      "key_errors": ["assert 6.0 == 4"], "likely_flaky": False}))
    if p == "plan":
        return reply(text=json.dumps({"hypotheses": [{"hypothesis": "mean divides by the wrong count",
                                                      "likelihood": "high"}],
                                      "steps": ["read calc/stats.py"], "suspected_files": ["calc/stats.py"],
                                      "test_command": "python -m pytest -q"}))
    if p == "investigate":
        tool_turns = [m for m in req.messages if m.role == "tool"]
        if not tool_turns:
            return reply(tool_calls=[ToolCall("c1", "repo_read_file", {"path": "calc/stats.py"})])
        return reply(tool_calls=[ToolCall("c2", "submit_root_cause", {
            "summary": "mean() divides by len(values) - 1 instead of len(values)",
            "category": "test_failure", "files": ["calc/stats.py"],
            "evidence": ["calc/stats.py:8 uses len(values) - 1"], "confidence": 0.93,
            "fix_strategy": "Divide by len(values)."})])
    if p == "generate_patch":
        return reply(text=json.dumps({"explanation": "Use the element count as the divisor.", "risk": "low", "edits": [
            {"path": "calc/stats.py", "search": "    return sum(values) / (len(values) - 1)\n",
             "replace": "    return sum(values) / len(values)\n"}]}))
    if p == "verify_patch":
        return reply(text=json.dumps({"verdict": "approve", "confidence": 0.9, "reasoning": "Fix is minimal and tests pass.",
                                      "risks": [], "feedback_for_retry": ""}))
    return reply(text="{}")
