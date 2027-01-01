# ReplayOps

Records what your services do, finds the failure that started an outage, and plays the outage back with one thing changed.

![An incident on the tape, with its cause and how it spread](docs/incident.png)

"Would a longer timeout have helped?" is a hard question after an outage. ReplayOps answers it from the recording:

![The same incident with payments-api working](docs/what-if.png)

## Try it

### With Docker

```
docker compose up --build -d
docker compose exec api python -m app.seed
```

Open http://localhost:3000. The API documentation is at http://localhost:8000/docs.

### Without Docker

You need [uv](https://docs.astral.sh/uv/) and Node.js 22. SQLite and threads stand in for PostgreSQL, Redis and the workers.

```
cd backend
uv sync
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app
```

In a second terminal:

```
cd frontend
npm ci
npm run dev
```

### Demo accounts

| Email | Role |
|---|---|
| demo@example.com | owner of the demo shop |

The password is `demo-password`. The seed script refuses to run with `ENVIRONMENT=production`.

### Send live traffic

The simulator is a small shop whose payment provider becomes slow after 20 seconds. An incident opens by itself.

```
cd backend
uv run python -m app.simulator --fault payment
```

In Docker, run `docker compose exec api python -m app.simulator --fault payment`.

## Record your own service

Create a key on the Set up page. Python services use the small library in `sdk/`:

```
pip install ./sdk
```

```python
from replayops_sdk import Recorder, ReplayOpsMiddleware

recorder = Recorder("http://localhost:8000", key="rpl_...", service="orders")
app.add_middleware(ReplayOpsMiddleware, recorder=recorder)

with recorder.span("http", "payments.charge", resource="payments-api"):
    ...
```

Services that already use OpenTelemetry can send their traces as JSON to `/api/v1/ingest/otlp/v1/traces`.

## How it works

```mermaid
flowchart LR
    service([Your services]) -- events or OpenTelemetry --> api[FastAPI]
    api -- without secrets --> stream[(Redis stream)]
    stream --> processor[Stream processor]
    processor -- events and incidents --> db[(PostgreSQL)]
    processor -- live update --> redis[(Redis)]
    redis --> api
    api -- replay job --> redis
    redis --> worker[Celery worker]
    worker --> engine[Replay engine]
    db --> engine
    api --> web[Next.js] --> browser([Browser])
```

**One clock.** The clocks of services disagree. A call cannot arrive before it was sent, so each pair of caller and callee limits how far their clocks can be apart. ReplayOps uses that to put all events on one line, and says how much it corrected.

**The cause, not the noise.** A failure that only passed on another failure is an effect. What remains is the cause, with the path by which it spread. ReplayOps also lists work that was done although the request failed, such as a card that was charged for an order that was never placed.

**A replay on paper.** The engine plays the recorded events on a virtual clock with one change: a dependency works, a timeout is longer, a call is retried. It does not run your code, and it has no way to reach a network, which a test enforces. Where the recording has no answer, it uses healthy runs of the same step and lists that as an assumption.

**Secrets are removed first.** Passwords, tokens, card numbers and email addresses are removed before an event enters the queue.

More about the choices is in [docs/decisions.md](docs/decisions.md).

## Tests

```
cd backend
uv run pytest
uv run ruff check .
```

53 tests run against a real, migrated database. CI runs them twice, on SQLite without Redis and on PostgreSQL with Redis, then builds the web app and starts the whole system with Docker Compose.

## Limits

- A replay is a model. It tells you whether a failure would have reached the customer according to the recording. It cannot find a bug in code that never ran.
- It can only reason about steps that were recorded.
- The library is for Python. Other languages can use OpenTelemetry.

## Layout

| Folder | Content |
|---|---|
| `backend/app/engine` | timeline, cause and replay, without any web code |
| `backend/app/pipeline.py`, `stream.py` | storing events and noticing incidents |
| `backend/app/api` | the HTTP API, version 1 |
| `sdk` | the recorder for Python services |
| `frontend` | the web app |

The code in `backend/app/core` (settings, database, sessions, cache, tasks, live updates, errors, logs) is small and knows nothing about this project.
