"""A small per-credential circuit breaker.

Each (provider, key, model) candidate gets its own breaker so that one
exhausted Gemini key does not block the others.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock


@dataclass
class BreakerState:
    failures: int = 0
    open_until: float = 0.0
    successes: int = 0
    total_failures: int = 0
    last_error: str | None = None
    last_error_at: float | None = None
    last_success_at: float | None = None

    def is_open(self, now: float | None = None) -> bool:
        return (now or time.time()) < self.open_until

    def state(self, now: float | None = None) -> str:
        now = now or time.time()
        if self.open_until and now < self.open_until:
            return "open"
        if self.open_until and now >= self.open_until and self.failures:
            return "half_open"
        return "closed"


@dataclass
class CircuitBreakerRegistry:
    failure_threshold: int = 3
    cooldown_seconds: float = 60.0
    _states: dict[str, BreakerState] = field(default_factory=dict)
    _lock: Lock = field(default_factory=Lock)

    def get(self, key: str) -> BreakerState:
        with self._lock:
            if key not in self._states:
                self._states[key] = BreakerState()
            return self._states[key]

    def allow(self, key: str) -> bool:
        return not self.get(key).is_open()

    def record_success(self, key: str) -> None:
        st = self.get(key)
        st.failures = 0
        st.open_until = 0.0
        st.successes += 1
        st.last_success_at = time.time()

    def record_failure(self, key: str, error: str, *, open_for: float | None = None) -> None:
        st = self.get(key)
        st.failures += 1
        st.total_failures += 1
        st.last_error = error[:300]
        st.last_error_at = time.time()
        if open_for is not None:
            st.open_until = time.time() + open_for
        elif st.failures >= self.failure_threshold:
            st.open_until = time.time() + self.cooldown_seconds

    def snapshot(self) -> dict[str, dict]:
        now = time.time()
        out = {}
        for k, st in self._states.items():
            out[k] = {
                "state": st.state(now),
                "failures": st.failures,
                "successes": st.successes,
                "total_failures": st.total_failures,
                "open_for_seconds": max(0, int(st.open_until - now)) if st.is_open(now) else 0,
                "last_error": st.last_error,
                "last_error_at": st.last_error_at,
                "last_success_at": st.last_success_at,
            }
        return out

    def reset(self) -> None:
        with self._lock:
            self._states.clear()
