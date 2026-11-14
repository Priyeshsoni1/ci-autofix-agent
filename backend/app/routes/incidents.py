"""Incident API: create, list, inspect, drive, approve, retry."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.runtime import can_resume, run_slice
from app.db import AgentEvent, Incident, IncidentStatus, get_session
from app.queue import get_queue
from app.schemas import ActivityOut, ApprovalRequest, EventOut, IncidentCreate, IncidentDetail, IncidentSummary
from app.security import require_api_key
from app.services.incidents import create_incident, get_incident_or_404, stats, to_detail, to_summary

router = APIRouter(prefix="/api/incidents", tags=["incidents"], dependencies=[Depends(require_api_key)])


@router.post("", response_model=IncidentDetail, status_code=201)
async def create(data: IncidentCreate, sess: AsyncSession = Depends(get_session)):
    inc = await create_incident(data)
    return to_detail(await get_incident_or_404(sess, inc.id))


@router.get("", response_model=list[IncidentSummary])
async def list_incidents(status: str | None = None, q: str | None = None, limit: int = Query(50, le=200),
                         offset: int = 0, sess: AsyncSession = Depends(get_session)):
    stmt = select(Incident).order_by(Incident.created_at.desc()).limit(limit).offset(offset)
    if status:
        stmt = stmt.where(Incident.status.in_(status.split(",")))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(Incident.title.ilike(like) | Incident.repo.ilike(like))
    rows = (await sess.execute(stmt)).scalars().all()
    return [to_summary(r) for r in rows]


@router.get("/stats")
async def incident_stats(sess: AsyncSession = Depends(get_session)):
    return await stats(sess)


@router.get("/activity", response_model=list[ActivityOut])
async def recent_activity(kind: str | None = None, limit: int = Query(80, le=300), sess: AsyncSession = Depends(get_session)):
    """Latest agent events across all incidents (Agent runs page)."""
    stmt = (select(AgentEvent, Incident.number, Incident.title).join(Incident, Incident.id == AgentEvent.incident_id)
            .order_by(AgentEvent.id.desc()).limit(limit))
    if kind:
        stmt = stmt.where(AgentEvent.kind.in_(kind.split(",")))
    rows = (await sess.execute(stmt)).all()
    return [ActivityOut(**EventOut.model_validate(ev).model_dump(), incident_number=num or 0, incident_title=title)
            for ev, num, title in rows]


@router.get("/{incident_id}", response_model=IncidentDetail)
async def get_incident(incident_id: str, sess: AsyncSession = Depends(get_session)):
    return to_detail(await get_incident_or_404(sess, incident_id))


@router.get("/{incident_id}/events", response_model=list[EventOut])
async def get_events(incident_id: str, after: int = 0, sess: AsyncSession = Depends(get_session)):
    await get_incident_or_404(sess, incident_id)
    rows = (await sess.execute(select(AgentEvent).where(AgentEvent.incident_id == incident_id, AgentEvent.id > after)
                               .order_by(AgentEvent.id).limit(500))).scalars().all()
    return rows


@router.get("/{incident_id}/patch", response_class=PlainTextResponse)
async def download_patch(incident_id: str, sess: AsyncSession = Depends(get_session)):
    inc = await get_incident_or_404(sess, incident_id)
    diff = (inc.patch or {}).get("diff")
    if not diff:
        raise HTTPException(404, "No patch generated yet")
    return PlainTextResponse(diff, headers={"Content-Disposition": f'attachment; filename="incident-{incident_id[:8]}.patch"'})


@router.post("/{incident_id}/run")
async def drive(incident_id: str, sess: AsyncSession = Depends(get_session)):
    """Advance the agent for one time-boxed slice (called by the dashboard / cron / worker)."""
    inc = await get_incident_or_404(sess, incident_id)
    if inc.status not in IncidentStatus.ACTIVE:
        return {"incident_id": incident_id, "status": inc.status}
    await sess.close()
    return await run_slice(incident_id)


@router.post("/{incident_id}/approval")
async def approve(incident_id: str, body: ApprovalRequest, sess: AsyncSession = Depends(get_session)):
    inc = await get_incident_or_404(sess, incident_id)
    if inc.status != IncidentStatus.AWAITING_APPROVAL:
        raise HTTPException(409, f"Incident is '{inc.status}', not awaiting approval")
    await sess.close()
    result = await run_slice(incident_id, resume=body.model_dump())
    return result


@router.post("/{incident_id}/retry")
async def retry(incident_id: str, sess: AsyncSession = Depends(get_session)):
    inc = await get_incident_or_404(sess, incident_id)
    if inc.status not in (IncidentStatus.FAILED, IncidentStatus.REJECTED):
        raise HTTPException(409, "Only failed or rejected incidents can be retried")
    thread = inc.thread_id or inc.id
    resumable = inc.status == IncidentStatus.FAILED and await can_resume(inc.id, thread)
    if not resumable:
        # start a fresh graph run on a new checkpoint thread
        n = (int(thread.rsplit("-r", 1)[1]) if "-r" in thread else 0) + 1
        inc.thread_id = f"{inc.id}-r{n}"
        for col in ("plan", "investigation", "root_cause", "patch", "test_result", "verification", "approval", "pr"):
            setattr(inc, col, None)
        inc.attempt = 0
    inc.status = IncidentStatus.QUEUED
    inc.error = None
    inc.completed_at = None
    sess.add(AgentEvent(incident_id=inc.id, agent="human", kind="info", name="retry requested",
                        payload={"resume_from_checkpoint": resumable, "thread_id": inc.thread_id}))
    await sess.commit()
    await get_queue().enqueue(inc.id)
    return {"incident_id": inc.id, "status": "queued", "resumed": resumable}


@router.delete("/{incident_id}", status_code=204)
async def delete_incident(incident_id: str, sess: AsyncSession = Depends(get_session)):
    inc = await get_incident_or_404(sess, incident_id)
    if inc.status in (IncidentStatus.RUNNING, IncidentStatus.CREATING_PR):
        raise HTTPException(409, "Incident is running")
    await sess.execute(delete(AgentEvent).where(AgentEvent.incident_id == incident_id))
    await sess.delete(inc)


@router.get("/{incident_id}/logs", response_class=PlainTextResponse)
async def raw_logs(incident_id: str, sess: AsyncSession = Depends(get_session)):
    inc = await get_incident_or_404(sess, incident_id)
    return PlainTextResponse(inc.raw_logs or "")

