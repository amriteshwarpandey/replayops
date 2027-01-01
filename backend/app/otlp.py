"""Translate OpenTelemetry spans (OTLP/HTTP in JSON) into events, so services that are already
instrumented need no new library."""

from datetime import UTC, datetime, timedelta

KINDS = {1: "task", 2: "request", 3: "call", 4: "publish", 5: "job"}
NAMES = {
    f"SPAN_KIND_{n}": i
    for i, n in enumerate(("UNSPECIFIED", "INTERNAL", "SERVER", "CLIENT", "PRODUCER", "CONSUMER"))
}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
CACHES = ("redis", "memcached", "valkey")


def value_of(value: dict):
    for key, item in value.items():
        if key == "intValue":
            return int(item)
        if key == "arrayValue":
            return [value_of(v) for v in item.get("values", [])]
        if key == "kvlistValue":
            return attributes_of(item.get("values", []))
        return item
    return None


def attributes_of(items: list[dict]) -> dict:
    return {i["key"]: value_of(i.get("value", {})) for i in items}


def to_events(payload: dict) -> list[dict]:
    events = []
    for group in payload.get("resourceSpans", []):
        resource = attributes_of(group.get("resource", {}).get("attributes", []))
        service = str(resource.get("service.name") or "unknown")
        for scope in group.get("scopeSpans", []):
            events += [_event(span, service) for span in scope.get("spans", [])]
    return events


def _event(span: dict, service: str) -> dict:
    a = attributes_of(span.get("attributes", []))
    kind = span.get("kind", 1)
    kind = KINDS.get(NAMES.get(kind, 1) if isinstance(kind, str) else kind, "task")
    system = a.get("db.system.name") or a.get("db.system")
    host = a.get("server.address") or a.get("net.peer.name") or a.get("peer.service")
    resource = None
    if system:
        kind = "cache" if system in CACHES else "db"
        namespace = a.get("db.namespace") or a.get("db.name")
        resource = f"{system}:{namespace}" if namespace and kind == "db" else str(system)
    elif kind == "call" and host:
        resource = str(host)
    start, end = int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"])
    status = span.get("status", {})
    failed = status.get("code") in (2, "STATUS_CODE_ERROR")
    error = status.get("message") or None
    for happened in span.get("events", []):
        if failed and happened.get("name") == "exception":
            detail = attributes_of(happened.get("attributes", []))
            error = (
                ": ".join(str(detail[k]) for k in ("exception.type", "exception.message") if detail.get(k))
                or error
            )
    return {
        "id": span["spanId"],
        "ts": (EPOCH + timedelta(microseconds=start // 1000)).isoformat(),
        "duration_ms": max(0, end - start) / 1e6,
        "service": service[:80],
        "kind": kind,
        "name": str(span.get("name") or "span")[:200],
        "status": "error" if failed else "ok",
        "error": error or ("failed without a message" if failed else None),
        "resource": resource[:120] if resource else None,
        "trace_id": span["traceId"],
        "parent_id": span.get("parentSpanId") or None,
        "message_id": str(a["messaging.message.id"])[:64] if a.get("messaging.message.id") else None,
        "attributes": a,
    }
