import ast
from datetime import UTC, datetime
from pathlib import Path

import pytest

import app.engine
from app.demo import PAYMENT_CLOCK_AHEAD_MS, Shop
from app.engine.replay import replay, suggestions
from app.engine.timeline import Ev, build, failure_chain, origins, root_causes, state_at, stranded_effects

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def ev(id, start=0, duration=10, parent=None, status="ok", service="a", kind="call", **extra):
    extra = {"name": id, "trace_id": "t"} | extra
    return Ev(id=id, start=start, duration=duration, parent_id=parent, status=status, service=service, kind=kind,
              error="boom" if status == "error" and "error" not in extra else extra.pop("error", None), **extra)  # fmt: skip


def graph_of(shop):
    keys = [
        "service",
        "kind",
        "name",
        "status",
        "trace_id",
        "parent_id",
        "error",
        "resource",
        "message_id",
        "side_effect",
        "attributes",
    ]
    return build(
        [
            Ev(id=e["id"], start=(datetime.fromisoformat(e["ts"]) - T0).total_seconds() * 1000, duration=e["duration_ms"],
               **{k: e[k] for k in keys})
            for e in shop.events
        ]
    )  # fmt: skip


@pytest.fixture(scope="module")
def payment():
    return graph_of(Shop(T0, 3).quiet(20).payment_slowdown(20).quiet(20, at=42))


@pytest.fixture(scope="module")
def redis():
    return graph_of(Shop(T0, 3).quiet(20).redis_outage(20).quiet(20, at=36))


# --- timeline ------------------------------------------------------------------------------------


def test_wrong_clock_is_found_and_corrected(payment):
    assert payment.offsets == {"payments": pytest.approx(PAYMENT_CLOCK_AHEAD_MS, abs=1)}
    for child, parent in payment.parent.items():
        assert payment.events[child].start >= payment.events[parent].start - 1


def test_nothing_is_listed_before_its_cause():
    """Even when a clock is so wrong, and the evidence so thin, that times cannot be corrected."""
    graph = build([ev("child", -500, 900, "parent", service="b"), ev("parent", 0, 100, status="error")])
    assert list(graph.events) == ["parent", "child"]


def test_causes(payment, redis):
    assert [c["subject"] for c in root_causes(payment)] == ["payments-api"]
    assert [c["subject"] for c in root_causes(redis)] == ["redis"]
    top = root_causes(payment)[0]
    assert top["explains"] == top["failures"]
    assert [payment.events[i].name for i in top["chain"]] == [
        "payments.charge",
        "POST /orders",
        "orders.create",
        "POST /checkout",
    ]


def test_failures_cross_a_queue():
    graph = build(
        [
            ev("request", 0, 50, kind="request"),
            ev("publish", 10, 5, "request", kind="publish", message_id="m1"),
            ev("job", 900, 50, kind="job", message_id="m1", status="error", trace_id="other"),
        ]
    )
    assert graph.parent["job"] == "publish" and "job" in graph.asynchronous
    assert origins(graph) == ["job"] and failure_chain(graph, "job") == ["job"]


def test_loops_and_missing_parents_do_no_harm():
    graph = build(
        [ev("a", 0, 1, "b", "error"), ev("b", 0, 1, "a", "error"), ev("c", 0, 1, "c"), ev("d", 0, 1, "gone")]
    )
    assert set(graph.events) == {"a", "b", "c", "d"}
    assert root_causes(graph) and replay(graph, [])


def test_very_deep_traces():
    chain = [ev(f"e{i}", i, 10_000 - i, f"e{i - 1}" if i else None, "error") for i in range(3000)]
    graph = build(chain)
    assert origins(graph) == ["e2999"]
    result = replay(graph, [{"type": "fix", "target": {"name": "e2999"}}])
    assert all(e["status"] == "ok" for e in result["events"])


def test_charged_but_failed(payment, redis):
    stranded = stranded_effects(payment)
    assert stranded and {s["name"] for s in stranded} == {"card-provider.charge"}
    assert len(stranded) == sum(e.failed and e.name == "POST /checkout" for e in payment.events.values())
    assert stranded_effects(redis) == []


def test_state_at_a_moment():
    graph = build(
        [
            ev("outer", 0, 100, status="error"),
            ev("inner", 10, 20, "outer", "error", service="b", resource="redis"),
        ]
    )
    assert state_at(graph, 15)["services"]["b"]["running"] == ["inner"]
    later = state_at(graph, 50)
    assert later["services"]["b"]["failed"] == 1 and later["resources"] == {"redis": "error"}
    assert later["services"]["a"]["running"] == ["outer"]
    assert state_at(graph, -1)["services"]["a"]["finished"] == 0


# --- replay --------------------------------------------------------------------------------------


def status(result):
    return {e["id"]: e["status"] for e in result["events"]}


def test_nothing_changed_means_nothing_changes(payment, redis):
    for graph in (payment, redis):
        result = replay(graph, [])
        assert result["before"] == result["after"]
        assert not any(e["changed"] for e in result["events"])
        for e in result["events"]:
            assert e["start"] == pytest.approx(graph.events[e["id"]].start, abs=2)
            assert e["duration"] == pytest.approx(graph.events[e["id"]].duration, abs=2)


def test_same_input_gives_the_same_digest(payment):
    change = [{"type": "fix", "target": {"resource": "payments-api"}}]
    assert (
        replay(payment, change)["digest"]
        == replay(payment, change)["digest"]
        != replay(payment, [])["digest"]
    )


def test_the_questions_people_ask(payment, redis):
    def after(graph, **change):
        return replay(graph, [change])["after"]["failed"]

    bad = replay(payment, [])["before"]["failed"]
    api = {"resource": "payments-api"}
    assert bad > 5
    assert after(payment, type="fix", target=api) == 0
    assert after(payment, type="timeout", target=api, ms=2400) == 0  # the provider needed up to 2.1 s
    assert 0 < after(payment, type="timeout", target=api, ms=1700) < bad
    assert after(payment, type="retry", target=api, attempts=3, delay_ms=100) == bad  # down the whole time
    assert after(payment, type="fallback", target=api) == 0
    assert after(redis, type="fix", target={"resource": "redis"}) == 0


def test_retries_work_once_the_resource_is_back():
    events = [
        ev("r", 0, 20, kind="request", status="error"),
        ev("q", 5, 10, "r", "error", resource="db"),
        ev("later", 500, 10, resource="db", trace_id="t2"),
    ]
    retry = {"type": "retry", "target": {"resource": "db"}, "attempts": 2}
    assert status(replay(build(events), [retry | {"delay_ms": 10}]))["r"] == "error"
    good = replay(build(events), [retry | {"delay_ms": 400}])
    assert status(good)["r"] == "ok"
    assert "back by then" in next(e["note"] for e in good["events"] if e["id"] == "q")


def test_a_longer_timeout_without_evidence_is_not_trusted():
    events = [ev("r", 0, 20, kind="request", status="error"), ev("c", 5, 10, "r", "error", error="timed out")]
    result = replay(build(events), [{"type": "timeout", "target": {"name": "c"}, "ms": 9000}])
    assert status(result)["r"] == "error" and "does not show how long" in result["assumptions"][0]


def test_injected_faults_follow_what_the_log_shows(redis):
    gone = replay(redis, [{"type": "fail", "target": {"name": "INSERT orders"}}])
    assert gone["after"]["failed"] > gone["before"]["failed"]
    assert any(e["status"] == "skipped" for e in gone["events"])  # no order, no confirmation job
    cart = replay(redis, [{"type": "fail", "target": {"name": "GET cart"}}])
    assert cart["after"]["failed"] == cart["before"]["failed"]  # checkout was seen coping without it


def test_slow_dependency_hits_a_timeout(redis):
    slow = [{"type": "latency", "target": {"name": "payments.charge"}, "factor": 10},
            {"type": "timeout", "target": {"name": "payments.charge"}, "ms": 800}]  # fmt: skip
    assert replay(redis, slow[:1])["after"]["p95_ms"] > 1000
    assert replay(redis, slow)["after"]["failed"] > 20


def test_parallel_steps_do_not_add_up():
    events = [
        ev("r", 0, 110, kind="request"),
        ev("x", 5, 100, "r", resource="x"),
        ev("y", 5, 90, "r", resource="y"),
        ev("z", 106, 2, "r"),
    ]
    result = replay(build(events), [{"type": "latency", "target": {"resource": "y"}, "factor": 2}])
    times = {e["id"]: (e["start"], e["duration"]) for e in result["events"]}
    assert times["x"] == (5, 100) and times["y"] == (5, 180)
    assert times["z"][0] == 186 and times["r"][1] == 190


def test_work_inside_a_repaired_call_fits_into_it(payment):
    graph = payment
    result = replay(graph, [{"type": "fix", "target": {"resource": "payments-api"}}])
    after = {e["id"]: e for e in result["events"]}
    repaired = [e for e in graph.events.values() if e.name == "payments.charge" and e.failed]
    assert repaired
    for call in repaired:
        end = after[call.id]["start"] + after[call.id]["duration"]
        for child in graph.children[call.id]:
            inner = after[child]
            assert graph.events[child].end > call.end  # it outlived the caller in the recording
            assert inner["inferred"] and inner["start"] + inner["duration"] <= end + 0.2


def test_side_effects_are_listed(payment):
    result = replay(payment, [])
    assert {o["name"] for o in result["outbox"]} == {"card-provider.charge", "email.send"}


def test_the_engine_cannot_reach_the_outside_world():
    """Checks the imports, so that a later change cannot quietly add a way out."""
    allowed = {"hashlib", "json", "collections", "dataclasses", "statistics", "re", "typing", "app"}
    for path in Path(app.engine.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            names += [node.module] if isinstance(node, ast.ImportFrom) else []
            for name in names:
                assert name.split(".")[0] in allowed and not (
                    name.startswith("app") and not name.startswith("app.engine")
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in ("open", "exec", "eval", "__import__")


def test_suggestions_are_valid_replays(payment):
    for s in suggestions(payment, root_causes(payment)):
        assert replay(payment, s["changes"])["digest"]
