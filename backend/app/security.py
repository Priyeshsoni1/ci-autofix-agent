"""Authentication, webhook verification and secret redaction."""

from __future__ import annotations

import hashlib
import hmac
import re

from fastapi import Header, HTTPException, Request, status

from app.config import get_settings


async def require_api_key(request: Request, x_api_key: str | None = Header(default=None)) -> None:
    expected = get_settings().app_api_key
    if not expected:
        return  # open in local development
    supplied = x_api_key or request.query_params.get("api_key")
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or missing API key")


async def require_worker_token(authorization: str | None = Header(default=None),
                               x_api_key: str | None = Header(default=None)) -> None:
    s = get_settings()
    token = (authorization or "").removeprefix("Bearer ").strip()
    if s.worker_token and token and hmac.compare_digest(token, s.worker_token):
        return
    if s.app_api_key and x_api_key and hmac.compare_digest(x_api_key, s.app_api_key):
        return
    if not s.worker_token and not s.app_api_key:
        return
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid worker token")


def verify_github_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    if not secret:
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", signature_header)


_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"sk-[A-Za-z0-9\-_]{20,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]{20,}=*"),
    re.compile(r"(?i)((?:password|passwd|secret|token|api[_-]?key)\s*[=:]\s*)['\"]?[^\s'\"]{6,}"),
    re.compile(r"postgres(?:ql)?://[^\s:]+:[^\s@]+@"),
]


def redact_secrets(text: str) -> str:
    if not text:
        return text
    out = text
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            out = pat.sub(lambda m: (m.group(1) if m.lastindex else "") + "[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out
