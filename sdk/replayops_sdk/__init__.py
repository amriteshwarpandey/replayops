"""Record what a service does and send it to ReplayOps in the background.

    recorder = Recorder("http://localhost:8000", key="rpl_...", service="orders")
    app.add_middleware(ReplayOpsMiddleware, recorder=recorder)
    http = httpx.Client(event_hooks=recorder.httpx_hooks())

    with recorder.span("db", "INSERT orders", resource="postgres:orders"):
        ...

Recording never breaks or slows the service: events wait in a bounded queue, a background thread
sends them, and when ReplayOps cannot be reached the oldest are dropped.
"""

from __future__ import annotations

import atexit
import logging
import queue
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

import httpx

log = logging.getLogger("replayops")
_current: ContextVar[tuple[str, str] | None] = ContextVar("replayops_span", default=None)  # (trace, span)


class Span:
    def __init__(self, event: dict):
        self.event = event

    def set(self, **attributes) -> None:
        self.event["attributes"].update(attributes)

    def fail(self, error: str) -> None:
        self.event["status"], self.event["error"] = "error", error


class Recorder:
    def __init__(self, url: str, key: str, service: str, *, flush_seconds: float = 2, max_queue: int = 10_000,
                 transport: httpx.BaseTransport | None = None):  # fmt: skip
        self.service, self.dropped = service, 0
        self._queue: queue.Queue[dict] = queue.Queue(max_queue)
        self._http = httpx.Client(
            base_url=url, headers={"Authorization": f"Bearer {key}"}, timeout=5, transport=transport
        )
        self._flush_seconds, self._stop = flush_seconds, threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="replayops", daemon=True)
        self._thread.start()
        atexit.register(self.close)

    @contextmanager
    def span(self, kind: str, name: str, *, resource: str | None = None, side_effect: bool = False,
             message_id: str | None = None, parent: tuple[str, str] | None = None, **attributes) -> Iterator[Span]:  # fmt: skip
        """Record the block as one event. An exception marks it as failed and is raised again."""
        above = parent or _current.get()
        trace = above[0] if above else secrets.token_hex(16)
        span_id = secrets.token_hex(8)
        span = Span(
            {
                "id": span_id, "ts": datetime.now(timezone.utc).isoformat(), "service": self.service, "kind": kind,
                "name": name[:200], "status": "ok", "error": None, "resource": resource, "trace_id": trace,
                "parent_id": above[1] if above else None, "message_id": message_id, "side_effect": side_effect,
                "attributes": dict(attributes),
            }
        )  # fmt: skip
        token, began = _current.set((trace, span_id)), time.perf_counter()
        try:
            yield span
        except BaseException as exc:
            span.fail(f"{type(exc).__name__}: {exc}")
            raise
        finally:
            _current.reset(token)
            span.event["duration_ms"] = round((time.perf_counter() - began) * 1000, 2)
            self._put(span.event)

    def _put(self, event: dict) -> None:
        try:
            self._queue.put_nowait(event)
        except queue.Full:
            self.dropped += 1
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(event)
            except (queue.Empty, queue.Full):
                pass

    def httpx_hooks(self) -> dict:
        """Event hooks that hand the current trace to the next service (W3C traceparent)."""

        def add_header(request: httpx.Request) -> None:
            if current := _current.get():
                request.headers["traceparent"] = f"00-{current[0]}-{current[1]}-01"

        return {"request": [add_header]}

    def flush(self) -> None:
        with self._lock:
            while True:
                batch = []
                while len(batch) < 500:
                    try:
                        batch.append(self._queue.get_nowait())
                    except queue.Empty:
                        break
                if not batch:
                    return
                try:
                    answer = self._http.post("/api/v1/ingest/events", json={"events": batch})
                    if answer.is_error:
                        self.dropped += len(batch)
                        log.warning("ReplayOps refused %d events: %s", len(batch), answer.status_code)
                except Exception as exc:  # a value that is not JSON must not stop the thread either
                    self.dropped += len(batch)
                    log.warning("could not send %d events: %s", len(batch), type(exc).__name__)
                    return

    def _loop(self) -> None:
        while not self._stop.wait(self._flush_seconds):
            self.flush()

    def close(self) -> None:
        if not self._stop.is_set():
            self._stop.set()
            self.flush()
            self._http.close()


def parse_traceparent(value: str) -> tuple[str, str] | None:
    parts = value.strip().lower().split("-")
    if len(parts) < 4 or len(parts[1]) != 32 or len(parts[2]) != 16:
        return None
    try:
        return (parts[1], parts[2]) if int(parts[1], 16) and int(parts[2], 16) else None
    except ValueError:
        return None


class ReplayOpsMiddleware:
    """ASGI middleware: one event per request, joined to the caller's trace."""

    def __init__(self, app, recorder: Recorder):
        self.app, self.recorder = app, recorder

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        parent = parse_traceparent(headers.get("traceparent", ""))
        with self.recorder.span("request", f"{scope['method']} {scope['path']}", parent=parent) as span:

            async def watch(message) -> None:
                if message["type"] == "http.response.start":
                    span.set(**{"http.status_code": message["status"]})
                    if message["status"] >= 500:
                        span.fail(f"HTTP {message['status']}")
                await send(message)

            try:
                await self.app(scope, receive, watch)
            finally:
                # The route template groups /orders/1 and /orders/2 under one name.
                if path := getattr(scope.get("route"), "path", None):
                    span.event["name"] = f"{scope['method']} {path}"[:200]
