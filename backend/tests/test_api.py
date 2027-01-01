import gzip
import json
import re
import sys
from datetime import timedelta
from pathlib import Path

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import func, select
from starlette.websockets import WebSocketDisconnect

from app import stream
from app.core.db import utcnow
from app.core.security import COOKIE
from app.demo import Shop
from app.models import Event, Incident
from app.pipeline import close_quiet_incidents, purge_old_events

sys.path.insert(0, str(Path(__file__).parents[2] / "sdk"))
from replayops_sdk import Recorder, ReplayOpsMiddleware, parse_traceparent

V1 = "/api/v1"


@pytest.fixture
def shop(client, make_user):
    _, auth = make_user()
    project = client.post(f"{V1}/projects", json={"name": "Shop"}, headers=auth).json()["id"]
    key = client.post(f"{V1}/projects/{project}/keys", json={"name": "k"}, headers=auth).json()
    return {"id": project, "auth": auth, "key": key, "ingest": {"Authorization": f"Bearer {key['key']}"}}


def send(client, shop, events):
    return client.post(f"{V1}/ingest/events", json={"events": events}, headers=shop["ingest"])


def incidents(client, shop):
    return client.get(f"{V1}/projects/{shop['id']}/incidents", headers=shop["auth"]).json()


@pytest.fixture
def broken(client, shop):
    recorded = Shop(utcnow() - timedelta(minutes=20), 5).quiet(20).payment_slowdown(20).quiet(10, at=42)
    assert send(client, shop, recorded.events).json() == {"accepted": len(recorded.events)}
    return shop | {"incident": incidents(client, shop)[0]["id"], "events": recorded.events}


def test_an_incident_opens_by_itself_and_is_explained(client, broken):
    assert len(incidents(client, broken)) == 1
    assert re.fullmatch(r"gateway: \d+ failures in a minute", incidents(client, broken)[0]["title"])
    url = f"{V1}/incidents/{broken['incident']}"
    analysis = client.get(f"{url}/analysis", headers=broken["auth"]).json()
    assert analysis["causes"][0]["subject"] == "payments-api"
    assert analysis["clock_offsets"]["payments"] == pytest.approx(420, abs=2)
    assert analysis["stranded_effects"]
    state = client.get(f"{url}/state?at=45000", headers=broken["auth"]).json()
    assert state["services"]["gateway"]["finished"] > 0


def test_replay_and_report(client, broken):
    url = f"{V1}/incidents/{broken['incident']}"
    change = {"type": "timeout", "target": {"resource": "payments-api"}, "ms": 3000}
    run = client.post(f"{url}/replays", json={"changes": [change]}, headers=broken["auth"]).json()
    assert (
        run["status"] == "done" and run["result"]["after"]["failed"] == 0 < run["result"]["before"]["failed"]
    )
    assert client.get(f"{V1}/replays/{run['id']}", headers=broken["auth"]).json()["digest"] == run["digest"]
    client.patch(url, json={"notes": "Raised the timeout."}, headers=broken["auth"])
    report = client.get(f"{url}/report.md", headers=broken["auth"]).text
    for part in ("payments-api", "times out after 3000 ms", "To repair", "Raised the timeout."):
        assert part in report
    for bad in (
        {"type": "timeout", "target": {"resource": "x"}},
        {"type": "fix", "target": {}},
        {"type": "x", "target": {"name": "y"}},
    ):
        assert (
            client.post(f"{url}/replays", json={"changes": [bad]}, headers=broken["auth"]).status_code == 422
        )


def test_events_are_stored_once_and_without_secrets(client, broken, db):
    count = db.scalar(select(func.count()).select_from(Event))
    send(client, broken, broken["events"])
    assert db.scalar(select(func.count()).select_from(Event)) == count
    assert len(incidents(client, broken)) == 1
    stored = json.dumps([e.attributes for e in db.scalars(select(Event))])
    assert "4242424242424242" not in stored and "asha@" not in stored and "[redacted]" in stored


def test_a_few_failures_are_not_an_incident(client, shop):
    quiet = Shop(utcnow() - timedelta(minutes=5), 6).quiet(50, every=1)
    quiet.payment_slowdown(51, 3)
    send(client, shop, quiet.events)
    assert incidents(client, shop) == []


def test_manual_incident_and_closing(client, shop, db):
    now = utcnow()
    body = {
        "title": "Customer saw an error",
        "started_at": (now - timedelta(minutes=5)).isoformat(),
        "ended_at": now.isoformat(),
    }
    made = client.post(f"{V1}/projects/{shop['id']}/incidents", json=body, headers=shop["auth"]).json()
    assert client.get(f"{V1}/incidents/{made['id']}/analysis", headers=shop["auth"]).json()["causes"] == []
    backwards = body | {"ended_at": body["started_at"]}
    assert (
        client.post(f"{V1}/projects/{shop['id']}/incidents", json=backwards, headers=shop["auth"]).status_code
        == 422
    )
    old = now - timedelta(hours=1)
    db.add(Incident(project_id=shop["id"], title="old", started_at=old, ended_at=old, created_at=old))
    db.commit()
    assert close_quiet_incidents() == 1


def test_search_pages_through_everything_once(client, broken):
    url, seen, cursor = f"{V1}/projects/{broken['id']}/events", [], {}
    while page := client.get(url, params={"limit": 40, **cursor}, headers=broken["auth"]).json():
        seen += [e["id"] for e in page]
        cursor = {"before": page[-1]["ts"], "before_id": page[-1]["id"]}
    assert len(seen) == len(set(seen)) == len(broken["events"])
    errors = client.get(url, params={"status": "error", "text": "timed out"}, headers=broken["auth"]).json()
    assert errors and all("ReadTimeout" in e["error"] for e in errors)
    assert client.get(url, params={"text": "100%_"}, headers=broken["auth"]).json() == []


def test_access(client, broken, make_user):
    stranger, auth = make_user("stranger@example.com")
    paths = [
        f"projects/{broken['id']}/events",
        f"incidents/{broken['incident']}",
        f"incidents/{broken['incident']}/analysis",
    ]
    assert [client.get(f"{V1}/{p}", headers=auth).status_code for p in paths] == [404] * 3
    client.put(
        f"{V1}/projects/{broken['id']}/members", json={"email": stranger.email}, headers=broken["auth"]
    )
    assert [client.get(f"{V1}/{p}", headers=auth).status_code for p in paths] == [200] * 3
    assert (
        client.post(f"{V1}/projects/{broken['id']}/keys", json={"name": "x"}, headers=auth).status_code == 403
    )
    assert (
        client.get(f"{V1}/{paths[0]}", headers=broken["ingest"]).status_code == 401
    )  # ingest keys only write
    client.delete(f"{V1}/projects/{broken['id']}/keys/{broken['key']['id']}", headers=broken["auth"])
    assert send(client, broken, broken["events"][:1]).status_code == 401


def test_overview_groups_incidents_by_cause(client, broken):
    body = client.get(f"{V1}/projects/{broken['id']}/overview", headers=broken["auth"]).json()
    assert body["patterns"][0]["cause"] == "payments-api"
    assert {s["service"] for s in body["services"]} == {"gateway", "orders", "payments", "worker"}


def test_opentelemetry(client, shop, db):
    now = int(utcnow().timestamp() * 1e9)

    def attr(key, value):
        return {"key": key, "value": {"stringValue": value}}

    spans = [
        {"traceId": "a" * 32, "spanId": "1" * 16, "name": "GET /x", "kind": 2, "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 50_000_000),
         "status": {"code": 2, "message": "bad"}, "attributes": [attr("enduser.token", "s3cret")]},
        {"traceId": "a" * 32, "spanId": "2" * 16, "parentSpanId": "1" * 16, "name": "SELECT", "kind": "SPAN_KIND_CLIENT",
         "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000), "attributes": [attr("db.system", "postgresql"), attr("db.name", "shop")]},
    ]  # fmt: skip
    payload = {
        "resourceSpans": [
            {"resource": {"attributes": [attr("service.name", "api")]}, "scopeSpans": [{"spans": spans}]}
        ]
    }
    url, headers = f"{V1}/ingest/otlp/v1/traces", shop["ingest"] | {"Content-Type": "application/json"}
    packed = gzip.compress(json.dumps(payload).encode())
    assert client.post(url, content=packed, headers=headers | {"Content-Encoding": "gzip"}).json() == {
        "partialSuccess": {}
    }
    rows = {e.name: e for e in db.scalars(select(Event))}
    assert (rows["SELECT"].kind, rows["SELECT"].resource, rows["SELECT"].parent_id) == (
        "db",
        "postgresql:shop",
        "1" * 16,
    )
    assert rows["GET /x"].status == "error" and rows["GET /x"].duration_ms == 50
    assert "s3cret" not in str(rows["GET /x"].attributes)
    bomb = gzip.compress(b"0" * 60_000_000)
    assert client.post(url, content=bomb, headers=headers | {"Content-Encoding": "gzip"}).status_code == 422
    assert client.post(url, content=b'{"resourceSpans": [5]}', headers=headers).status_code == 422
    assert (
        client.post(
            url, content=b"x", headers=shop["ingest"] | {"Content-Type": "application/x-protobuf"}
        ).status_code
        == 422
    )


def test_old_events_go_but_incidents_keep_theirs(client, shop, db):
    old = Shop(utcnow() - timedelta(days=40), 5).quiet(5).payment_slowdown(10)
    other = Shop(utcnow() - timedelta(days=50), 6).quiet(20)
    send(client, shop, old.events)
    send(client, shop, other.events)
    assert purge_old_events() == len(other.events)
    assert db.scalar(select(func.count()).select_from(Event)) == len(old.events)


def test_queue(client, shop, db, monkeypatch):
    redis = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(stream, "redis_client", lambda: redis)
    send(client, shop, Shop(utcnow(), 1).quiet(3).events)
    queued = str(redis.xrange("events"))
    assert "4242424242424242" not in queued and "asha@" not in queued  # cleaned before it is queued
    assert db.scalar(select(func.count()).select_from(Event)) == 0
    assert stream.Processor(redis, "a").step(block_ms=1) == 1
    assert db.scalar(select(func.count()).select_from(Event)) > 0


def test_live_feed(client, broken):
    url = f"{V1}/projects/{broken['id']}/ws"
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(url):
        pass
    client.cookies.set(COOKIE, broken["auth"]["Authorization"].split()[1])
    with client.websocket_connect(url) as ws:
        send(client, broken, Shop(utcnow(), 99).quiet(1).events)
        assert ws.receive_json()["type"] == "events"


def test_sdk_joins_two_services(client, shop, db):
    """Two instrumented services call each other; their events arrive as one trace."""

    def relay(request):
        answer = client.post(request.url.path, content=request.content, headers=dict(request.headers))
        return httpx.Response(answer.status_code, content=answer.content)

    def recorder(service):
        return Recorder(
            "http://x", shop["key"]["key"], service, flush_seconds=999, transport=httpx.MockTransport(relay)
        )

    from fastapi.testclient import TestClient

    front, back = recorder("front"), recorder("back")
    inner = FastAPI()
    inner.add_middleware(ReplayOpsMiddleware, recorder=back)

    @inner.get("/stock/{sku}")
    def stock(sku: str):
        with back.span("db", "SELECT stock", resource="postgres:stock", password="x"):
            raise RuntimeError("connection lost")

    backend = TestClient(inner, raise_server_exceptions=False)
    with front.span("request", "GET /page"), front.span("call", "stock.get", resource="stock-api") as call:
        request = httpx.Request("GET", "http://back/stock/7")
        front.httpx_hooks()["request"][0](request)
        if backend.get("/stock/7", headers=dict(request.headers)).status_code == 500:
            call.fail("HTTP 500")
    front.close()
    back.close()
    rows = {e.name: e for e in db.scalars(select(Event))}
    assert set(rows) == {"GET /page", "stock.get", "GET /stock/{sku}", "SELECT stock"}
    assert len({e.trace_id for e in rows.values()}) == 1
    assert rows["GET /stock/{sku}"].parent_id == rows["stock.get"].id
    assert rows["SELECT stock"].error == "RuntimeError: connection lost"


def test_sdk_never_breaks_the_service():
    def dead(_):
        raise httpx.ConnectError("no route")

    recorder = Recorder(
        "http://x", "k", "s", flush_seconds=999, max_queue=5, transport=httpx.MockTransport(dead)
    )
    for i in range(20):
        with recorder.span("task", f"n{i}", value=object()):
            pass
    recorder.close()
    assert recorder.dropped == 20
    assert parse_traceparent("00-" + "a" * 32 + "-" + "b" * 16 + "-01") == ("a" * 32, "b" * 16)
    for bad in (
        "",
        "x",
        "00-" + "0" * 32 + "-" + "b" * 16 + "-01",
        "00-" + "z" * 32 + "-" + "b" * 16 + "-01",
    ):
        assert parse_traceparent(bad) is None


def test_seed(client):
    from app.seed import seed

    seed()
    client.post(f"{V1}/auth/login", json={"email": "demo@example.com", "password": "demo-password"})
    project = client.get(f"{V1}/projects").json()[0]["id"]
    found = client.get(f"{V1}/projects/{project}/incidents").json()
    assert len(found) == 3 and {i["status"] for i in found} == {"closed"}
    patterns = {
        p["cause"]: p["incidents"] for p in client.get(f"{V1}/projects/{project}/overview").json()["patterns"]
    }
    assert patterns == {"redis": 2, "payments-api": 1}
