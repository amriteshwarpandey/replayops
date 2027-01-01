"""Rebuild what caused what from events recorded by services whose clocks disagree."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from statistics import median

ENTRY_KINDS = ("request", "job")


@dataclass
class Ev:
    """One event. Times are milliseconds from the start of the incident window."""

    id: str
    start: float
    duration: float
    service: str
    kind: str
    name: str
    status: str
    trace_id: str
    parent_id: str | None = None
    error: str | None = None
    resource: str | None = None
    message_id: str | None = None
    side_effect: bool = False
    attributes: dict = field(default_factory=dict)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def failed(self) -> bool:
        return self.status == "error"


@dataclass
class Graph:
    events: dict[str, Ev]  # in causal order
    parent: dict[str, str]
    children: dict[str, list[str]]
    asynchronous: set[str]  # jobs joined through a queue: their parent did not wait for them
    offsets: dict[str, float]  # service -> milliseconds its clock was ahead


def build(events: list[Ev]) -> Graph:
    by_id = {e.id: e for e in sorted(events, key=lambda e: (e.start, e.id))}
    publishers = {e.message_id: e.id for e in by_id.values() if e.kind == "publish" and e.message_id}
    parent: dict[str, str] = {}
    asynchronous: set[str] = set()
    for e in by_id.values():
        if e.kind == "job" and e.message_id in publishers:
            parent[e.id] = publishers[e.message_id]
            asynchronous.add(e.id)
        elif e.parent_id in by_id and e.parent_id != e.id:
            parent[e.id] = e.parent_id
    _break_cycles(parent)
    offsets = clock_offsets(by_id, parent, asynchronous)
    for e in by_id.values():
        e.start -= offsets.get(e.service, 0)
    children: dict[str, list[str]] = defaultdict(list)
    for child, above in parent.items():
        children[above].append(child)
    for group in children.values():
        group.sort(key=lambda i: (by_id[i].start, i))
    return Graph(_causal_order(by_id, parent), parent, dict(children), asynchronous, offsets)


def _break_cycles(parent: dict[str, str]) -> None:
    """Broken senders can report a loop. Cut it, so that every walk upwards ends."""
    safe: set[str] = set()
    for start in list(parent):
        path, node = [], start
        seen: set[str] = set()
        while node in parent and node not in safe:
            if node in seen:
                del parent[node]
                break
            seen.add(node)
            path.append(node)
            node = parent[node]
        safe.update(path)


def clock_offsets(by_id: dict[str, Ev], parent: dict[str, str], asynchronous: set[str]) -> dict[str, float]:
    """Estimate how far each service's clock is ahead, the way NTP does.

    A caller records [t1, t4] and the callee [t2, t3] for the same call. Network time is about equal
    in both directions, so the callee's clock is ahead by ((t2 - t1) + (t3 - t4)) / 2. Calls that
    timed out are left out, because there the callee may have ended long after the caller gave up.
    """
    samples: dict[tuple[str, str], list[float]] = defaultdict(list)
    for child_id, parent_id in parent.items():
        child, above = by_id[child_id], by_id[parent_id]
        if child.service == above.service or child_id in asynchronous or above.failed:
            continue
        if child.duration <= above.duration:
            samples[above.service, child.service].append(
                ((child.start - above.start) + (child.end - above.end)) / 2
            )
    links: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for (a, b), values in samples.items():
        skew = median(values)
        links[a].append((b, skew))
        links[b].append((a, -skew))
    called = {b for _, b in samples}
    callers = sorted({a for a, _ in samples}, key=lambda s: (s in called, s))
    offsets: dict[str, float] = {}
    for root in callers:  # the service at the front is the reference clock
        if root in offsets:
            continue
        offsets[root] = 0.0
        queue = deque([root])
        while queue:
            service = queue.popleft()
            for other, skew in links[service]:
                if other not in offsets:
                    offsets[other] = offsets[service] + skew
                    queue.append(other)
    return {s: round(o, 1) for s, o in offsets.items() if abs(o) >= 1}


def _causal_order(by_id: dict[str, Ev], parent: dict[str, str]) -> dict[str, Ev]:
    """By time, except that nothing comes before its cause."""
    effective: dict[str, tuple] = {}

    def key(i: str) -> tuple:
        chain = []
        while i not in effective and i in parent:
            chain.append(i)
            i = parent[i]
        if i not in effective:
            effective[i] = (by_id[i].start, 0)
        for child in reversed(chain):
            above = effective[parent[child]]
            effective[child] = max((by_id[child].start, 0), (above[0], above[1] + 1))
        return effective[chain[0]] if chain else effective[i]

    return {i: by_id[i] for i in sorted(by_id, key=lambda i: (*key(i), i))}


def origins(graph: Graph) -> list[str]:
    """Failures that no other failure explains."""
    return [
        i
        for i, e in graph.events.items()
        if e.failed
        and not any(graph.events[c].failed for c in graph.children.get(i, ()) if c not in graph.asynchronous)
    ]


def failure_chain(graph: Graph, event_id: str) -> list[str]:
    """From an original failure up to the last thing it broke."""
    chain = [event_id]
    while (above := graph.parent.get(chain[-1])) and (
        graph.events[above].failed or graph.events[above].kind == "publish"
    ):
        chain.append(above)
    while len(chain) > 1 and not graph.events[chain[-1]].failed:
        chain.pop()
    return chain


def subject(e: Ev) -> str:
    """What to blame: the shared resource if there is one, otherwise the operation."""
    return e.resource or f"{e.service}: {e.name}"


def root_causes(graph: Graph, limit: int = 3) -> list[dict]:
    """Group original failures by subject and rank the groups.

    Three signs point to a cause: it explains many of the failures, it came first, and it is
    something several services share. The score is a ranking aid, not a probability.
    """
    failures = [e for e in graph.events.values() if e.failed]
    if not failures:
        return []
    first, last = min(e.start for e in failures), max(e.start for e in failures)
    groups: dict[str, list[str]] = defaultdict(list)
    for i in origins(graph):
        groups[subject(graph.events[i])].append(i)
    ranked = []
    for name, ids in groups.items():
        explained = {link for i in ids for link in failure_chain(graph, i)}
        start = min(graph.events[i].start for i in ids)
        services = {graph.events[i].service for i in ids}
        coverage = sum(graph.events[i].failed for i in explained) / len(failures)
        early = 1.0 if last == first else 1 - (start - first) / (last - first)
        shared = min(1.0, (len(services) - 1) / 2) if graph.events[ids[0]].resource else 0.0
        # Show the failure that travelled furthest, since that is the one customers noticed.
        example = min(ids, key=lambda i: (-len(failure_chain(graph, i)), graph.events[i].start))
        ranked.append(
            {
                "subject": name,
                "score": round(0.6 * coverage + 0.25 * early + 0.15 * shared, 3),
                "explains": sum(graph.events[i].failed for i in explained),
                "failures": len(failures),
                "origin_count": len(ids),
                "first_at": round(start, 1),
                "services": sorted(services),
                "error": graph.events[example].error,
                "chain": failure_chain(graph, example),
            }
        )
    return sorted(ranked, key=lambda r: (-r["score"], r["subject"]))[:limit]


def stranded_effects(graph: Graph) -> list[dict]:
    """Effects that reached the outside world although the request around them failed, such as a card
    that was charged for an order nobody got. These need repair after the incident."""
    found = []
    for i, e in graph.events.items():
        if not e.side_effect or e.failed:
            continue
        top = i
        while (above := graph.parent.get(top)) and top not in graph.asynchronous:
            top = above
        if top != i and graph.events[top].failed:
            found.append({"id": i, "service": e.service, "name": e.name, "request": graph.events[top].name,
                          "trace_id": e.trace_id, "at": round(e.start, 1)})  # fmt: skip
    return found


def state_at(graph: Graph, moment: float) -> dict:
    """Fold the log up to one moment: what was running, and what had failed by then."""
    services: dict[str, dict] = {}
    resources: dict[str, str] = {}
    for e in sorted(graph.events.values(), key=lambda e: e.end):
        s = services.setdefault(e.service, {"running": [], "finished": 0, "failed": 0, "last_error": None})
        if e.start > moment or e.kind == "log":
            continue
        if e.end > moment:
            s["running"].append(e.name)
            continue
        s["finished"] += 1
        if e.failed:
            s["failed"] += 1
            s["last_error"] = e.error
        if e.resource:
            resources[e.resource] = e.status
    return {"services": dict(sorted(services.items())), "resources": dict(sorted(resources.items()))}


def signature(graph: Graph) -> str:
    causes = root_causes(graph, 1)
    return causes[0]["subject"] if causes else "unknown"
