import json
import zlib
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.core.cache import rate_limit
from app.core.errors import Unauthorized, Unprocessable
from app.core.security import DB, bearer_token, hash_secret
from app.models import IngestKey
from app.otlp import to_events
from app.pipeline import clean
from app.schemas import BatchIn
from app.stream import submit

router = APIRouter(prefix="/ingest", tags=["ingestion"])
MAX_BODY = 5_000_000


def _project(request: Request, db: DB) -> str:
    key = db.scalar(select(IngestKey).where(IngestKey.key_hash == hash_secret(bearer_token(request) or "")))
    if key is None or key.revoked_at:
        raise Unauthorized("The ingest key is not valid.")
    rate_limit(f"ingest:{key.project_id}", 600)
    return key.project_id


ProjectId = Annotated[str, Depends(_project)]


def _accept(project_id: str, events: list[dict]) -> dict:
    try:
        batch = BatchIn.model_validate({"events": events})
    except ValidationError as exc:
        details = exc.errors(include_url=False, include_input=False, include_context=False)[:10]
        raise Unprocessable("Some events are not valid.", details=details) from exc
    submit(project_id, [clean(e.model_dump(mode="json")) for e in batch.events])
    return {"accepted": len(batch.events)}


@router.post("/events", status_code=202)
def events(body: BatchIn, project_id: ProjectId) -> dict:
    """Receive events from the SDK. Secrets are removed before anything is queued or stored."""
    submit(project_id, [clean(e.model_dump(mode="json")) for e in body.events])
    return {"accepted": len(body.events)}


@router.post("/otlp/v1/traces")
async def otlp(request: Request, project_id: ProjectId) -> dict:
    """Receive OpenTelemetry traces as OTLP/HTTP with JSON encoding.

    Set `OTEL_EXPORTER_OTLP_ENDPOINT` to `.../api/v1/ingest/otlp` and the protocol to `http/json`.
    """
    if "json" not in request.headers.get("content-type", ""):
        raise Unprocessable("Send OTLP as JSON: set the exporter protocol to http/json.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            raise Unprocessable("The body is too large.")

    def work() -> None:
        try:
            spans = to_events(json.loads(_unpack(bytes(body), request.headers.get("content-encoding"))))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise Unprocessable("The body is not valid OTLP JSON.") from exc
        for i in range(0, len(spans), 1000):
            _accept(project_id, spans[i : i + 1000])

    await run_in_threadpool(work)
    return {"partialSuccess": {}}


def _unpack(body: bytes, encoding: str | None) -> bytes:
    if encoding != "gzip":
        return body
    unpacker = zlib.decompressobj(wbits=31)  # limited, so a small body cannot expand without end
    try:
        data = unpacker.decompress(body, MAX_BODY * 4)
    except zlib.error as exc:
        raise Unprocessable("The body is not valid gzip.") from exc
    if unpacker.unconsumed_tail:
        raise Unprocessable("The body is too large.")
    return data
