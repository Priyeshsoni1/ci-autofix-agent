"""GitHub webhook: failed ``workflow_run`` events become incidents automatically."""

from __future__ import annotations

import json

from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import select

from app.config import get_settings
from app.db import Incident, session_scope
from app.schemas import IncidentCreate
from app.security import verify_github_signature
from app.services.incidents import create_incident

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

IGNORED_BRANCH_PREFIXES = ("autofix/",)  # never react to our own PR branches


@router.post("/github")
async def github_webhook(request: Request, x_github_event: str = Header(default=""),
                         x_hub_signature_256: str | None = Header(default=None)):
    s = get_settings()
    body = await request.body()
    if not s.github_webhook_secret:
        raise HTTPException(503, "GITHUB_WEBHOOK_SECRET is not configured")
    if not verify_github_signature(s.github_webhook_secret, body, x_hub_signature_256):
        raise HTTPException(401, "Invalid signature")
    if x_github_event == "ping":
        return {"ok": True, "pong": True}
    if x_github_event != "workflow_run":
        return {"ok": True, "ignored": f"event {x_github_event}"}
    payload = json.loads(body)
    run = payload.get("workflow_run") or {}
    if payload.get("action") != "completed" or run.get("conclusion") not in ("failure", "timed_out"):
        return {"ok": True, "ignored": "not a failed completed run"}
    repo = (payload.get("repository") or {}).get("full_name")
    branch = run.get("head_branch") or ""
    if branch.startswith(IGNORED_BRANCH_PREFIXES):
        return {"ok": True, "ignored": "autofix branch"}
    if s.allowed_repo_list and (repo or "").lower() not in s.allowed_repo_list:
        return {"ok": True, "ignored": "repository not allowed"}
    run_id = str(run.get("id"))
    async with session_scope() as sess:
        existing = (await sess.execute(select(Incident.id).where(Incident.workflow_run_id == run_id,
                                                                 Incident.repo == repo))).scalar()
    if existing:
        return {"ok": True, "duplicate": existing}
    inc = await create_incident(
        IncidentCreate(title=f"{run.get('name', 'workflow')} failed on {branch or run.get('head_sha', '')[:7]}",
                       repo=repo, ref=branch or run.get("head_sha"), workflow_run_id=run_id),
        source="github_webhook", workflow_name=run.get("name"), commit_sha=run.get("head_sha"),
    )
    return {"ok": True, "incident_id": inc.id}
