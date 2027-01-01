"""Load the events of an incident and run the engine on them."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.core.cache import cache_get, cache_set
from app.engine import timeline
from app.engine.replay import suggestions
from app.models import Event, Incident

BEFORE, AFTER = timedelta(seconds=30), timedelta(seconds=30)


def load_graph(db: Session, incident: Incident) -> tuple[timeline.Graph, bool]:
    """(graph, whether events were left out). Traces are loaded whole: one that started before the
    window still belongs to the story."""
    start = incident.started_at - BEFORE
    window = (Event.project_id == incident.project_id, Event.ts.between(start, incident.ended_at + AFTER))
    traces = select(Event.trace_id).where(*window).distinct()
    limit = settings.max_incident_events
    rows = db.scalars(
        select(Event)
        .where(Event.project_id == incident.project_id, Event.trace_id.in_(traces))
        .where(
            Event.ts.between(start - timedelta(minutes=10), incident.ended_at + AFTER + timedelta(minutes=10))
        )
        .order_by(Event.ts, Event.id)
        .limit(limit + 1)
    ).all()
    events = [
        timeline.Ev(
            id=r.id, start=(r.ts - start).total_seconds() * 1000, duration=r.duration_ms, service=r.service,
            kind=r.kind, name=r.name, status=r.status, trace_id=r.trace_id, parent_id=r.parent_id, error=r.error,
            resource=r.resource, message_id=r.message_id, side_effect=r.side_effect, attributes=r.attributes,
        )
        for r in rows[:limit]
    ]  # fmt: skip
    return timeline.build(events), len(rows) > limit


def analyse(db: Session, incident: Incident) -> dict:
    graph, truncated = load_graph(db, incident)
    key = f"analysis:{incident.id}:{len(graph.events)}:{incident.ended_at.timestamp()}"
    if cached := cache_get(key):
        return cached
    causes = timeline.root_causes(graph)
    highlighted = {i for c in causes[:1] for i in c["chain"]}
    result = {
        "origin": (incident.started_at - BEFORE).isoformat(),
        "truncated": truncated,
        "causes": causes,
        "suggestions": suggestions(graph, causes),
        "stranded_effects": timeline.stranded_effects(graph),
        "clock_offsets": graph.offsets,
        "events": [
            {
                "id": e.id,
                "start": round(e.start, 1),
                "duration": round(e.duration, 1),
                "service": e.service,
                "kind": e.kind,
                "name": e.name,
                "status": e.status,
                "error": e.error,
                "resource": e.resource,
                "trace_id": e.trace_id,
                "parent": graph.parent.get(e.id),
                "queued": e.id in graph.asynchronous,
                "side_effect": e.side_effect,
                "on_main_chain": e.id in highlighted,
            }
            for e in graph.events.values()
        ],
    }
    cache_set(key, result, ttl=600)
    return result


def report_markdown(incident: Incident, analysis: dict, replays: list[dict]) -> str:
    events = {e["id"]: e for e in analysis["events"]}
    lines = [
        f"# {incident.title}",
        "",
        f"- Started: {incident.started_at:%Y-%m-%d %H:%M:%S} UTC",
        f"- Last failure: {incident.ended_at:%Y-%m-%d %H:%M:%S} UTC",
        f"- Failed operations: {sum(e['status'] == 'error' for e in analysis['events'])} of {len(events)} recorded",
        "",
        "## Likely causes",
        "",
    ]
    for cause in analysis["causes"] or []:
        lines.append(
            f"1. **{cause['subject']}** explains {cause['explains']} of {cause['failures']} failures. First error: {cause['error']}"
        )
    if analysis["causes"]:
        lines += ["", "## How it spread", ""]
        for i in analysis["causes"][0]["chain"]:
            e = events[i]
            lines.append(f"1. `{e['service']}` {e['name']}: {e['error'] or e['status']}")
    if stranded := analysis["stranded_effects"]:
        lines += ["", "## To repair", "", "These took effect although the request around them failed:", ""]
        lines += [f"- {s['name']} in trace `{s['trace_id']}`" for s in stranded]
    for run in replays:
        before, after = run["result"]["before"], run["result"]["after"]
        what = "; ".join(describe(c) for c in run["changes"]) or "no change"
        lines += [
            "",
            f"## Replay: {what}",
            "",
            f"Failed requests and jobs: {before['failed']} before, {after['failed']} after.",
        ]
        lines += [f"- Assumption: {a}" for a in run["result"]["assumptions"]]
    if incident.notes:
        lines += ["", "## Notes", "", incident.notes]
    return "\n".join(lines) + "\n"


def describe(change: dict) -> str:
    t = change["target"]
    target = t.get("resource") or " ".join(filter(None, (t.get("service"), t.get("name"))))
    return {
        "fix": f"{target} works",
        "fail": f"{target} fails",
        "timeout": f"{target} times out after {change.get('ms') or 0:g} ms",
        "latency": f"{target} takes {change.get('factor') or 1:g} times as long",
        "retry": f"{target} is retried {change.get('attempts')} times",
        "fallback": f"callers cope without {target}",
    }[change["type"]]
