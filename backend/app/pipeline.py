"""Store events and notice incidents."""

import logging
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, exists, func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.core.db import session_scope, utcnow
from app.core.realtime import hub
from app.engine.redact import redact, redact_text
from app.engine.timeline import ENTRY_KINDS
from app.models import Event, Incident, Project

log = logging.getLogger(__name__)
MINUTE = timedelta(seconds=60)


def clean(event: dict) -> dict:
    """Runs before an event is queued, so secrets never reach Redis, the database or a log."""
    return event | {
        "attributes": redact(event.get("attributes") or {}),
        "error": redact_text(event["error"]) if event.get("error") else None,
        "name": redact_text(event["name"])[:200],
    }


def process_events(project_id: str, events: list[dict]) -> int:
    """Append events and update incidents. Sending a batch again changes nothing."""
    announced = None
    with session_scope() as db:
        insert = postgresql.insert if db.get_bind().dialect.name == "postgresql" else sqlite.insert
        rows = [
            {**e, "project_id": project_id, "ts": datetime.fromisoformat(e["ts"]), "received_at": utcnow()}
            for e in {e["id"]: e for e in events}.values()
        ]
        new = {
            row[0]
            for row in db.execute(insert(Event).on_conflict_do_nothing().returning(Event.id), rows).all()
        }
        failures = sorted(
            r["ts"] for r in rows if r["id"] in new and r["status"] == "error" and r["kind"] in ENTRY_KINDS
        )
        if failures:
            announced = _notice(db, project_id, failures)
    if new:
        hub.publish(f"project:{project_id}", {"type": "events", "count": len(new)})
    if announced:
        hub.publish(f"project:{project_id}", {"type": "incident", "id": announced})
    return len(new)


def _notice(db: Session, project_id: str, failures: list[datetime]) -> str | None:
    """Extend the running incident, or open one when failures pile up."""
    db.execute(select(Project.id).where(Project.id == project_id).with_for_update())
    quiet = timedelta(minutes=settings.quiet_minutes)
    touched = None
    for ts in failures:
        incident = db.scalar(
            select(Incident)
            .where(Incident.project_id == project_id, Incident.source == "detected")
            .where(Incident.started_at <= ts + quiet, Incident.ended_at >= ts - quiet)
            .order_by(Incident.started_at.desc())
            .limit(1)
        )
        if incident:
            incident.started_at = min(incident.started_at, ts)
            if ts > incident.ended_at:
                incident.ended_at = ts
                if incident.status == "closed" and incident.ended_at > utcnow() - quiet:
                    incident.status = "open"
            continue
        failed, total = _count(db, project_id, ts - MINUTE, ts)
        if failed < settings.incident_min_failures or failed < total * settings.incident_min_ratio:
            continue
        first = db.scalar(
            select(func.min(Event.ts)).where(
                _entry(project_id), Event.status == "error", Event.ts.between(ts - MINUTE, ts)
            )
        )
        worst = db.execute(
            select(Event.service, func.count())
            .where(_entry(project_id), Event.status == "error", Event.ts.between(ts - MINUTE, ts))
            .group_by(Event.service)
            .order_by(func.count().desc(), Event.service)
            .limit(1)
        ).one()
        incident = Incident(
            project_id=project_id,
            title=f"{worst[0]}: {failed} failures in a minute",
            started_at=first,
            ended_at=ts,
        )
        db.add(incident)
        db.flush()
        touched = incident.id
    return touched


def _entry(project_id: str):
    """Requests and jobs at the edge. A request made by another recorded service is not counted,
    or one failure deep in a chain would look like several."""
    above = aliased(Event)
    inner = exists().where(and_(above.project_id == Event.project_id, above.id == Event.parent_id))
    return and_(Event.project_id == project_id, Event.kind.in_(ENTRY_KINDS), ~inner)


def _count(db: Session, project_id: str, start: datetime, end: datetime) -> tuple[int, int]:
    rows = dict(
        tuple(r)
        for r in db.execute(
            select(Event.status, func.count())
            .where(_entry(project_id), Event.ts.between(start, end))
            .group_by(Event.status)
        )
    )
    return rows.get("error", 0), sum(rows.values())


def close_quiet_incidents() -> int:
    cutoff = utcnow() - timedelta(minutes=settings.quiet_minutes)
    with session_scope() as db:
        quiet = db.scalars(
            select(Incident).where(
                Incident.status == "open", Incident.source == "detected", Incident.ended_at < cutoff,
                Incident.created_at < cutoff,
            )
        ).all()  # fmt: skip
        for incident in quiet:
            incident.status = "closed"
        found = [(i.project_id, i.id) for i in quiet]
    for project_id, incident_id in found:
        hub.publish(f"project:{project_id}", {"type": "incident", "id": incident_id})
    return len(found)


def purge_old_events() -> int:
    """Drop events past the retention time, except those that belong to an incident."""
    cutoff, margin = utcnow() - timedelta(days=settings.retention_days), timedelta(minutes=2)
    removed = 0
    with session_scope() as db:
        for project_id in db.scalars(select(Project.id)).all():
            keep = [
                Event.ts.between(i.started_at - margin, i.ended_at + margin)
                for i in db.scalars(select(Incident).where(Incident.project_id == project_id))
            ]
            statement = delete(Event).where(Event.project_id == project_id, Event.ts < cutoff)
            removed += db.execute(statement.where(*(~k for k in keep))).rowcount
    return removed
