import logging

from app.analysis import load_graph
from app.core.db import session_scope
from app.core.realtime import hub
from app.core.tasks import celery_app
from app.engine.replay import replay
from app.models import Incident, Replay
from app.pipeline import close_quiet_incidents, purge_old_events

log = logging.getLogger(__name__)
celery_app.conf.beat_schedule = {
    "close-quiet": {"task": "close_quiet", "schedule": 60},
    "purge": {"task": "purge", "schedule": 24 * 3600},
}


@celery_app.task(name="run_replay")
def run_replay(replay_id: str) -> None:
    with session_scope() as db:
        row = db.get(Replay, replay_id)
        if row is None or row.status != "queued":
            return
        incident = db.get(Incident, row.incident_id)
        graph, _ = load_graph(db, incident)
        project_id, changes = incident.project_id, row.changes
    try:
        result = replay(graph, changes)
    except Exception:
        log.exception("replay failed", extra={"replay_id": replay_id})
        result = None
    with session_scope() as db:
        row = db.get(Replay, replay_id)
        row.status = "done" if result else "failed"
        row.result, row.digest = result, result["digest"] if result else None
    hub.publish(f"project:{project_id}", {"type": "replay", "id": replay_id})


@celery_app.task(name="close_quiet")
def close_quiet() -> int:
    return close_quiet_incidents()


@celery_app.task(name="purge")
def purge() -> int:
    return purge_old_events()
