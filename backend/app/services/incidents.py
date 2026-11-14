"""Incident lifecycle operations used by the API, webhook and worker."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import AgentEvent, Incident, IncidentStatus, session_scope
from app.queue import get_queue
from app.schemas import IncidentCreate, IncidentDetail, IncidentSummary


def check_repo_allowed(repo: str | None) -> None:
    allowed = get_settings().allowed_repo_list
    if repo and allowed and repo.lower() not in allowed:
        raise HTTPException(403, f"Repository {repo} is not in ALLOWED_REPOS")


async def create_incident(data: IncidentCreate, *, source: str = "manual", workflow_name: str | None = None,
                          commit_sha: str | None = None) -> Incident:
    s = get_settings()
    check_repo_allowed(data.repo)
    if not data.logs.strip() and not (data.repo and data.workflow_run_id):
        raise HTTPException(422, "Provide CI logs, or a repository plus a GitHub Actions run id/URL.")
    if data.workflow_run_id and not data.repo:
        raise HTTPException(422, "A workflow run requires the repository (owner/name).")
    title = data.title.strip() or _guess_title(data)
    inc = Incident(
        title=title[:300], source=source if not data.workflow_run_id or source != "manual" else "github_run",
        repo=data.repo, ref=data.ref, commit_sha=commit_sha, workflow_run_id=data.workflow_run_id,
        workflow_name=workflow_name, test_command=data.test_command or None, raw_logs=data.logs[-s.max_log_chars:],
        status=IncidentStatus.QUEUED, stage="received",
    )
    async with session_scope() as sess:
        inc.number = int((await sess.execute(select(func.coalesce(func.max(Incident.number), 0)))).scalar() or 0) + 1
        sess.add(inc)
        await sess.flush()
        sess.add(AgentEvent(incident_id=inc.id, agent="system", kind="info", name="incident received",
                            payload={"source": inc.source, "repo": inc.repo, "ref": inc.ref,
                                     "workflow_run_id": inc.workflow_run_id, "log_chars": len(inc.raw_logs)}))
    if data.auto_start:
        await get_queue().enqueue(inc.id)
    return inc


def _guess_title(data: IncidentCreate) -> str:
    for line in reversed(data.logs.strip().splitlines()[-200:]):
        line = line.strip()
        if any(k in line for k in ("Error", "FAILED", "Exception", "error:")):
            return line[:160]
    if data.repo:
        return f"CI failure in {data.repo}" + (f" (run {data.workflow_run_id})" if data.workflow_run_id else "")
    return "CI failure"


def to_summary(inc: Incident) -> IncidentSummary:
    return IncidentSummary(
        id=inc.id, number=inc.number or 0, title=inc.title, source=inc.source, repo=inc.repo, ref=inc.ref, status=inc.status, stage=inc.stage,
        attempt=inc.attempt or 0, created_at=inc.created_at, updated_at=inc.updated_at, completed_at=inc.completed_at,
        category=(inc.log_summary or {}).get("category"), root_cause=(inc.root_cause or {}).get("summary"),
        pr_url=(inc.pr or {}).get("url"), tests=(inc.test_result or {}).get("status"),
        llm_calls=inc.llm_calls or 0, tool_calls=inc.tool_calls or 0,
        tokens=(inc.input_tokens or 0) + (inc.output_tokens or 0), commit_sha=inc.commit_sha,
        confidence=(inc.root_cause or {}).get("confidence"), agent_time_ms=inc.agent_time_ms or 0,
        pr_number=(inc.pr or {}).get("number"),
    )


def to_detail(inc: Incident) -> IncidentDetail:
    logs = inc.raw_logs or ""
    return IncidentDetail(
        **{k: getattr(inc, k) for k in IncidentDetail.model_fields if hasattr(inc, k) and k not in
           ("logs_preview", "logs_length")},
        logs_preview=logs[-60_000:], logs_length=len(logs),
    )


async def get_incident_or_404(sess: AsyncSession, incident_id: str) -> Incident:
    inc = await sess.get(Incident, incident_id)
    if inc is None:
        raise HTTPException(404, "Incident not found")
    return inc


async def stats(sess: AsyncSession) -> dict[str, Any]:
    rows = (await sess.execute(select(Incident.status, func.count()).group_by(Incident.status))).all()
    by_status = {r[0]: r[1] for r in rows}
    total = sum(by_status.values())
    agg = (await sess.execute(select(func.coalesce(func.sum(Incident.input_tokens), 0),
                                     func.coalesce(func.sum(Incident.output_tokens), 0),
                                     func.coalesce(func.sum(Incident.llm_calls), 0),
                                     func.coalesce(func.sum(Incident.tool_calls), 0)))).one()
    done = (await sess.execute(select(Incident.agent_time_ms).where(Incident.status == IncidentStatus.COMPLETED)
                               .where(Incident.agent_time_ms > 0))).scalars().all()
    pr_rows = (await sess.execute(select(Incident.pr).where(Incident.pr.is_not(None)))).scalars().all()
    prs = sum(1 for p in pr_rows if (p or {}).get("url"))
    finished = by_status.get("completed", 0) + by_status.get("failed", 0) + by_status.get("rejected", 0)
    cats = (await sess.execute(select(Incident.log_summary).where(Incident.log_summary.is_not(None)))).scalars().all()
    by_category: dict[str, int] = {}
    for c in cats:
        k = (c or {}).get("category") or "unknown"
        by_category[k] = by_category.get(k, 0) + 1
    return {
        "total": total, "by_status": by_status, "by_category": by_category,
        "active": sum(by_status.get(k, 0) for k in IncidentStatus.ACTIVE),
        "awaiting_approval": by_status.get(IncidentStatus.AWAITING_APPROVAL, 0),
        "success_rate": round(by_status.get("completed", 0) / finished, 3) if finished else None,
        "avg_time_to_fix_s": round(sum(done) / len(done) / 1000, 1) if done else None,
        "input_tokens": int(agg[0]), "output_tokens": int(agg[1]), "llm_calls": int(agg[2]),
        "tool_calls": int(agg[3]), "prs_opened": prs,
    }
