from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from pydantic import AwareDatetime
from sqlalchemy import case, func, select, tuple_

from app.access import check_project, incident_for
from app.analysis import analyse, load_graph, report_markdown
from app.core.cache import rate_limit
from app.core.db import utcnow
from app.core.errors import NotFound
from app.core.security import DB, CurrentUser
from app.core.tasks import enqueue
from app.engine.timeline import signature, state_at
from app.models import Event, Incident, Replay
from app.schemas import (
    EventOut,
    IncidentIn,
    IncidentOut,
    IncidentPatch,
    ReplayIn,
    ReplayOut,
)
from app.tasks import run_replay

router = APIRouter()


@router.get("/projects/{project_id}/events", tags=["events"])
def search(
    project_id: str,
    db: DB,
    user: CurrentUser,
    status: Literal["ok", "error"] | None = None,
    service: str | None = None,
    trace_id: str | None = None,
    text: Annotated[str | None, Query(max_length=100)] = None,
    before: AwareDatetime | None = None,
    before_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[EventOut]:
    """Newest first. For the next page pass `ts` and `id` of the last event."""
    check_project(db, user, project_id)
    query = select(Event).where(Event.project_id == project_id)
    if status:
        query = query.where(Event.status == status)
    if service:
        query = query.where(Event.service == service)
    if trace_id:
        query = query.where(Event.trace_id == trace_id)
    if text:
        query = query.where(
            Event.name.icontains(text, autoescape=True) | Event.error.icontains(text, autoescape=True)
        )
    if before:
        query = query.where(tuple_(Event.ts, Event.id) < (before, before_id or ""))
    return db.scalars(query.order_by(Event.ts.desc(), Event.id.desc()).limit(limit)).all()


@router.get("/projects/{project_id}/overview", tags=["analytics"])
def overview(project_id: str, db: DB, user: CurrentUser) -> dict:
    """Events per service over the last day, and how often incidents shared a cause."""
    check_project(db, user, project_id)
    since = utcnow() - timedelta(days=1)
    services = [
        {"service": name, "events": count, "failed": failed, "last_at": last}
        for name, count, failed, last in db.execute(
            select(
                Event.service,
                func.count(),
                func.sum(case((Event.status == "error", 1), else_=0)),
                func.max(Event.ts),
            )
            .where(Event.project_id == project_id, Event.ts >= since)
            .group_by(Event.service)
            .order_by(Event.service)
        )
    ]
    patterns: dict[str, dict] = {}
    recent = db.scalars(
        select(Incident)
        .where(Incident.project_id == project_id, Incident.started_at > utcnow() - timedelta(days=30))
        .order_by(Incident.started_at.desc())
        .limit(20)
    )
    for incident in recent:
        name = signature(load_graph(db, incident)[0])
        entry = patterns.setdefault(name, {"cause": name, "incidents": 0, "last_at": incident.started_at})
        entry["incidents"] += 1
    return {
        "services": services,
        "patterns": sorted(patterns.values(), key=lambda p: -p["incidents"]),
    }


@router.get("/projects/{project_id}/incidents", tags=["incidents"])
def incidents(project_id: str, db: DB, user: CurrentUser) -> list[IncidentOut]:
    check_project(db, user, project_id)
    return db.scalars(
        select(Incident)
        .where(Incident.project_id == project_id)
        .order_by(Incident.started_at.desc())
        .limit(100)
    ).all()


@router.post("/projects/{project_id}/incidents", status_code=201, tags=["incidents"])
def open_incident(project_id: str, body: IncidentIn, db: DB, user: CurrentUser) -> IncidentOut:
    """Look at any period, for example when a customer reports a problem nobody noticed."""
    check_project(db, user, project_id)
    incident = Incident(project_id=project_id, source="manual", **body.model_dump())
    db.add(incident)
    db.commit()
    return incident


@router.get("/incidents/{incident_id}", tags=["incidents"])
def get_incident(incident_id: str, db: DB, user: CurrentUser) -> IncidentOut:
    return incident_for(db, user, incident_id)


@router.patch("/incidents/{incident_id}", tags=["incidents"])
def update_incident(incident_id: str, body: IncidentPatch, db: DB, user: CurrentUser) -> IncidentOut:
    incident = incident_for(db, user, incident_id)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(incident, field, value)
    db.commit()
    return incident


@router.get("/incidents/{incident_id}/analysis", tags=["incidents"])
def analysis(incident_id: str, db: DB, user: CurrentUser) -> dict:
    """Events in causal order, ranked causes, clock corrections and replays worth trying."""
    return analyse(db, incident_for(db, user, incident_id))


@router.get("/incidents/{incident_id}/state", tags=["incidents"])
def state(
    incident_id: str, db: DB, user: CurrentUser, at: Annotated[float, Query(description="ms from the origin")]
) -> dict:
    """What every service was doing at one moment, rebuilt from the log."""
    graph, _ = load_graph(db, incident_for(db, user, incident_id))
    return state_at(graph, at)


@router.get("/incidents/{incident_id}/report.md", tags=["incidents"])
def report(incident_id: str, db: DB, user: CurrentUser) -> PlainTextResponse:
    incident = incident_for(db, user, incident_id)
    runs = db.scalars(
        select(Replay)
        .where(Replay.incident_id == incident.id, Replay.status == "done")
        .order_by(Replay.created_at)
    )
    text = report_markdown(
        incident, analyse(db, incident), [{"changes": r.changes, "result": r.result} for r in runs]
    )
    return PlainTextResponse(text, media_type="text/markdown")


@router.post("/incidents/{incident_id}/replays", status_code=202, tags=["replays"])
def start_replay(incident_id: str, body: ReplayIn, db: DB, user: CurrentUser) -> ReplayOut:
    """Simulate the incident with changes. Nothing is called: recorded effects are only listed."""
    incident = incident_for(db, user, incident_id)
    rate_limit(f"replay:{user.id}", 60)
    changes = [c.model_dump(exclude_none=True) for c in body.changes]
    row = Replay(incident_id=incident.id, created_by=user.id, changes=changes)
    db.add(row)
    db.commit()
    enqueue(run_replay, row.id)
    db.refresh(row)
    return row


@router.get("/incidents/{incident_id}/replays", tags=["replays"])
def replays(incident_id: str, db: DB, user: CurrentUser) -> list[ReplayOut]:
    incident = incident_for(db, user, incident_id)
    return db.scalars(
        select(Replay).where(Replay.incident_id == incident.id).order_by(Replay.created_at.desc()).limit(30)
    ).all()


@router.get("/replays/{replay_id}", tags=["replays"])
def get_replay(replay_id: str, db: DB, user: CurrentUser) -> ReplayOut:
    row = db.get(Replay, replay_id)
    if row is None:
        raise NotFound("Replay not found.")
    incident_for(db, user, row.incident_id)
    return row
