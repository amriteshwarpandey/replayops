"""Replay recorded events on a virtual clock with something changed, and see what follows.

This is a model built from the recording, not a run of the real code. It answers "would this failure
still have reached the customer?" from evidence in the log, and lists every assumption it makes
where the log has no answer.

Rules
  * An operation that failed by itself keeps failing, unless a change removes the cause.
  * An operation that failed because something it called failed recovers when all of those recover.
  * An operation that never saw a failure fails on a new one, unless the log shows it coping with
    a failure of the same operation before.
  * Time that was never recorded, such as what a request does after the point where it used to
    crash, is taken from healthy runs of the same operation.
"""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from statistics import median

from app.engine.timeline import ENTRY_KINDS, Graph

CHANGES = ("fix", "fail", "timeout", "retry", "fallback", "latency")
QUICK_FAILURE_MS = 5.0


@dataclass
class Outcome:
    start: float
    end: float
    status: str
    inferred: bool = False  # part of the time comes from other runs
    note: str | None = None


class Replay:
    def __init__(self, graph: Graph, changes: list[dict]):
        self.graph, self.changes = graph, changes
        self.outcomes: dict[str, Outcome] = {}
        self.assumptions: dict[str, None] = {}  # ordered set
        self.healthy: dict[tuple[str, str], list[float]] = defaultdict(list)
        for e in graph.events.values():
            if not e.failed:
                self.healthy[e.service, e.name].append(e.duration)
        self.outages = self._outages()
        self.tolerated = {
            (graph.events[p].service, graph.events[p].name, graph.events[c].name)
            for c, p in graph.parent.items()
            if graph.events[c].failed and not graph.events[p].failed and c not in graph.asynchronous
        }

    def run(self) -> dict:
        waiting = [(i, e.start) for i, e in self.graph.events.items() if i not in self.graph.parent]
        while waiting:  # playing a request can add the jobs it queued
            waiting += self._play(*waiting.pop())
        return self._result()

    # --- evidence ------------------------------------------------------------------------------

    def _outages(self) -> dict[str, list[tuple[float, float]]]:
        """Per resource, the periods in which every recorded use failed."""
        uses = defaultdict(list)
        for e in self.graph.events.values():
            if e.resource:
                uses[e.resource].append(e)
        found = {}
        for resource, events in uses.items():
            events.sort(key=lambda e: e.start)
            periods, began = [], None
            for e in events:
                if e.failed and began is None:
                    began = e.start
                elif not e.failed and began is not None:
                    periods.append((began, e.start))
                    began = None
            if began is not None:
                periods.append((began, float("inf")))
            found[resource] = periods
        return found

    def _is_down(self, resource: str, moment: float) -> bool:
        return any(a <= moment < b for a, b in self.outages.get(resource, ()))

    def _typical(self, e) -> float:
        runs = self.healthy.get((e.service, e.name))
        if runs:
            return median(runs)
        self._assume(
            f"There is no healthy run of '{e.name}' in this window, so its time is assumed to be 0 ms."
        )
        return 0.0

    def _assume(self, text: str) -> None:
        self.assumptions[text] = None

    def _changes_for(self, e, kind: str) -> dict | None:
        for change in self.changes:
            if change["type"] == kind and _matches(change["target"], e):
                return change
        return None

    # --- simulation ----------------------------------------------------------------------------

    def _play(self, event_id: str, start: float) -> list[tuple[str, float]]:
        """Play one operation and everything below it, starting at a virtual time. Returns the jobs
        it queued, each with its own start: they run later and nobody waits for them.

        Iterative on purpose: a trace can nest deeper than Python's recursion limit.
        """
        stack, jobs = [_Frame(self.graph.events[event_id], start)], []
        while stack:
            frame = stack[-1]
            kids = [
                c for c in self.graph.children.get(frame.event.id, ()) if c not in self.graph.asynchronous
            ]
            if frame.next < len(kids):
                child = self.graph.events[kids[frame.next]]
                frame.next += 1
                if frame.stopped_at is not None and child.start >= frame.stopped_at - 1:
                    self._skip(
                        child.id, frame.moment(child.start), "Never reached, because an earlier step fails."
                    )
                else:
                    stack.append(_Frame(child, frame.moment(child.start)))
                continue
            stack.pop()
            e, outcome = frame.event, self._finish(frame, kids)
            self.outcomes[e.id] = outcome
            if e.failed and outcome.status == "ok" and self._changes_for(e, "fix"):
                jobs = self._squeeze(e.id, outcome, jobs)
            if stack:
                above = stack[-1]
                above.done.append((e.end, outcome.end))
                if above.stopped_at is None and not e.failed and self._hurts(above.event, e.id):
                    above.stopped_at = e.end
            for job in self.graph.children.get(e.id, ()):
                if job not in self.graph.asynchronous:
                    continue
                if outcome.status == "ok" or e.failed:
                    jobs.append((job, outcome.end + max(0.0, self.graph.events[job].start - e.end)))
                else:
                    self._skip(job, outcome.end, "The message that starts it is never sent.")
        return jobs

    def _squeeze(self, event_id: str, outcome: Outcome, jobs: list[tuple[str, float]]):
        """A repaired call ends sooner than the recorded work inside it did. Fit that work, and the
        jobs it queued, into the new time, or the callee would still look as slow as in the outage."""
        inside, todo = set(), [event_id]
        while todo:
            for child in self.graph.children.get(todo.pop(), ()):
                if child not in self.graph.asynchronous:
                    inside.add(child)
                    todo.append(child)
        last = max((self.outcomes[i].end for i in inside), default=outcome.end)
        if last <= outcome.end:
            return jobs
        share = (outcome.end - outcome.start) / (last - outcome.start)

        def at(moment: float) -> float:
            return outcome.start + (moment - outcome.start) * share

        for i in inside:
            o = self.outcomes[i]
            note = o.note or "Quicker, because the call that started it takes its usual time here."
            self.outcomes[i] = Outcome(at(o.start), at(o.end), o.status, True, note)
        self._assume(
            "Work inside a repaired dependency was only recorded while it was slow. It is shortened to fit the usual time."
        )
        return [(job, at(start) if self.graph.parent[job] in inside else start) for job, start in jobs]

    def _skip(self, event_id: str, moment: float, note: str) -> None:
        todo = [event_id]
        while todo:
            i = todo.pop()
            self.outcomes[i] = Outcome(moment, moment, "skipped", note=note)
            todo += self.graph.children.get(i, ())

    def _finish(self, frame: "_Frame", kids: list[str]) -> Outcome:
        e = frame.event
        recorded_bad = [c for c in kids if self.graph.events[c].failed]
        still_bad = [c for c in kids if self._hurts(e, c)]
        end, inferred, note, status = frame.moment(e.end), False, None, e.status

        if e.failed and recorded_bad:  # it failed because of something it called
            if not still_bad:
                status, inferred = "ok", True
                end = max([frame.start + self._typical(e), *(self.outcomes[c].end for c in kids)])
                note = "Recovers, because what it called no longer fails."
                self._assume(
                    "Steps that come after the point where a request used to fail were never recorded, so they are not listed."
                )
        elif e.failed:  # it failed by itself
            status, end, inferred, note = self._own_failure(e, frame.start)
        elif still_bad:
            status, note = "error", f"Fails, because '{self.graph.events[still_bad[0]].name}' now fails."
            end = self.outcomes[still_bad[0]].end

        if self._changes_for(e, "fail") and status == "ok":
            status, note = "error", "Made to fail by this replay."
            end, inferred = frame.start + QUICK_FAILURE_MS, False
        if (change := self._changes_for(e, "latency")) and status == "ok":
            end = frame.start + (end - frame.start) * change["factor"]
            note = f"Takes {change['factor']:g} times as long."
        if (change := self._changes_for(e, "timeout")) and end - frame.start > change["ms"]:
            status, end, inferred = "error", frame.start + change["ms"], False
            note = f"Cut off by the {change['ms']:g} ms timeout."
        if status == "error" and (change := self._changes_for(e, "retry")):
            status, end, inferred, note = self._retry(e, change, end, note)
        return Outcome(frame.start, end, status, inferred, note)

    def _own_failure(self, e, start: float) -> tuple[str, float, bool, str | None]:
        same = ("error", start + e.duration, False, None)
        if self._changes_for(e, "fix"):
            return "ok", start + self._typical(e), True, "Works, because this replay removes its cause."
        if (change := self._changes_for(e, "timeout")) and change["ms"] > e.duration and _was_timeout(e):
            # Did the other side finish after the caller gave up? Then its real time is known.
            callee = [
                self.graph.events[c]
                for c in self.graph.children.get(e.id, ())
                if not self.graph.events[c].failed
            ]
            needed = max((c.end - e.start for c in callee), default=None)
            if needed is None:
                self._assume(
                    f"'{e.name}' timed out and the log does not show how long it needed, so a longer timeout does not help it here."
                )
                return same
            if needed <= change["ms"]:
                return "ok", start + needed, False, f"Finishes after {needed:.0f} ms, within the new timeout."
            return (
                "error",
                start + change["ms"],
                False,
                f"Would need {needed:.0f} ms, longer than the new timeout.",
            )
        return same

    def _retry(self, e, change: dict, end: float, note: str | None) -> tuple[str, float, bool, str | None]:
        if not e.resource:
            self._assume(f"'{e.name}' names no resource, so the log cannot show whether a retry would work.")
            return "error", end, False, note
        moment = end
        for attempt in range(1, change["attempts"] + 1):
            moment += change["delay_ms"] * (2 ** (attempt - 1))
            if not self._is_down(e.resource, moment):
                return (
                    "ok",
                    moment + self._typical(e),
                    True,
                    f"Works on retry {attempt}: {e.resource} was back by then.",
                )
            moment += min(e.duration, QUICK_FAILURE_MS)
        return (
            "error",
            moment,
            False,
            f"Still fails after {change['attempts']} retries: {e.resource} was down all along.",
        )

    def _hurts(self, parent, child_id: str) -> bool:
        """Does the outcome of this child make its parent fail?"""
        child, outcome = self.graph.events[child_id], self.outcomes[child_id]
        if outcome.status != "error" or self._changes_for(child, "fallback"):
            return False
        if child.failed and not parent.failed:
            return False  # the log shows that it coped
        return child.failed or (parent.service, parent.name, child.name) not in self.tolerated

    # --- result --------------------------------------------------------------------------------

    def _result(self) -> dict:
        events, outbox = [], []
        for i, e in self.graph.events.items():
            o = self.outcomes[i]
            events.append(
                {
                    "id": i,
                    "start": round(o.start, 1),
                    "duration": round(o.end - o.start, 1),
                    "status": o.status,
                    "before": e.status,
                    "changed": o.status != e.status,
                    "inferred": o.inferred,
                    "note": o.note,
                }
            )
            if e.side_effect and o.status == "ok":
                outbox.append({"id": i, "service": e.service, "name": e.name, "at": round(o.start, 1),
                               "new": e.failed})  # fmt: skip
        entries = [
            i for i, e in self.graph.events.items() if e.kind in ENTRY_KINDS and not self._inside_entry(i)
        ]
        result = {
            "before": self._summary(
                entries, lambda i: (self.graph.events[i].status, self.graph.events[i].duration)
            ),
            "after": self._summary(
                entries, lambda i: (self.outcomes[i].status, self.outcomes[i].end - self.outcomes[i].start)
            ),
            "events": events,
            "outbox": outbox,
            "assumptions": list(self.assumptions),
        }
        result["digest"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
        return result

    def _inside_entry(self, i: str) -> bool:
        """A request made by another recorded service is part of that one, not a customer request."""
        return i in self.graph.parent and i not in self.graph.asynchronous

    @staticmethod
    def _summary(entries: list[str], look) -> dict:
        seen = [(status, ms) for status, ms in map(look, entries) if status != "skipped"]
        times = sorted(d for _, d in seen)
        return {
            "entries": len(seen),
            "failed": sum(s == "error" for s, _ in seen),
            "p95_ms": round(times[min(len(times) - 1, int(len(times) * 0.95))], 1) if times else 0,
        }


class _Frame:
    """An operation being played, and which of its steps are done."""

    def __init__(self, event, start: float):
        self.event, self.start, self.next = event, start, 0
        self.done: list[tuple[float, float]] = []  # (recorded end, replayed end)
        self.stopped_at: float | None = None  # recorded time after which nothing is reached

    def moment(self, recorded: float) -> float:
        """Where a recorded time falls in the replay.

        It keeps its distance to the steps that had finished by then. Steps that were still running
        ran in parallel, or outlived a caller that gave up, so they delay nothing.
        """
        before = [(r, v) for r, v in self.done if r <= recorded + 1]
        if not before:
            return self.start + max(0.0, recorded - self.event.start)
        return max(v for _, v in before) + max(0.0, recorded - max(r for r, _ in before))


def _matches(target: dict, e) -> bool:
    """Every given part must match. An empty target matches nothing, never everything."""
    given = {k: v for k, v in target.items() if k in ("service", "name", "resource") and v}
    return bool(given) and all(getattr(e, k) == v for k, v in given.items())


def _was_timeout(e) -> bool:
    text = f"{e.error or ''} {e.attributes.get('error.type', '')}".lower()
    return "timeout" in text or "timed out" in text or "deadline" in text


def replay(graph: Graph, changes: list[dict]) -> dict:
    return Replay(graph, changes).run()


def suggestions(graph: Graph, causes: list[dict]) -> list[dict]:
    """Changes worth trying first for the leading cause."""
    if not causes:
        return []
    event = graph.events[causes[0]["chain"][0]]
    target = (
        {"resource": event.resource} if event.resource else {"service": event.service, "name": event.name}
    )
    found = [
        {
            "label": f"What if {causes[0]['subject']} had worked?",
            "changes": [{"type": "fix", "target": target}],
        }
    ]
    if _was_timeout(event):
        longer = round(max(1000, event.duration * 3))
        found.append({"label": f"Would a {longer} ms timeout have helped?",
                      "changes": [{"type": "timeout", "target": target, "ms": longer}]})  # fmt: skip
    if event.resource:
        found.append({"label": f"Would 3 retries on {event.resource} have helped?",
                      "changes": [{"type": "retry", "target": target, "attempts": 3, "delay_ms": 200}]})  # fmt: skip
    found.append({"label": f"What if callers coped without {causes[0]['subject']}?",
                  "changes": [{"type": "fallback", "target": target}]})  # fmt: skip
    return found
