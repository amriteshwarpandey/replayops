from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Kind = Literal["request", "call", "db", "cache", "publish", "job", "task", "log"]
Id = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w.:-]+$")]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class EventIn(BaseModel):
    id: Id
    ts: AwareDatetime
    duration_ms: float = Field(0, ge=0, le=86_400_000, allow_inf_nan=False)
    service: str = Field(min_length=1, max_length=80)
    kind: Kind
    name: str = Field(min_length=1, max_length=200)
    status: Literal["ok", "error"] = "ok"
    error: str | None = Field(None, max_length=10_000)
    resource: str | None = Field(None, max_length=120)
    trace_id: Id
    parent_id: Id | None = None
    message_id: Id | None = None
    side_effect: bool = False
    attributes: dict[str, Any] = {}


class BatchIn(BaseModel):
    events: list[EventIn] = Field(min_length=1, max_length=1000)


class EventOut(Out):
    id: str
    ts: datetime
    duration_ms: float
    service: str
    kind: str
    name: str
    status: str
    error: str | None
    resource: str | None
    trace_id: str
    parent_id: str | None
    side_effect: bool
    attributes: dict


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ProjectOut(Out):
    id: str
    name: str
    role: str


class MemberIn(BaseModel):
    email: str = Field(max_length=320)
    role: Literal["member", "owner"] = "member"


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class KeyOut(Out):
    id: str
    name: str
    hint: str
    created_at: datetime
    revoked_at: datetime | None


class KeyCreated(KeyOut):
    key: str


class IncidentIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    started_at: AwareDatetime
    ended_at: AwareDatetime

    @model_validator(mode="after")
    def _window(self):
        seconds = (self.ended_at - self.started_at).total_seconds()
        if not 0 < seconds <= 6 * 3600:
            raise ValueError("the end must come after the start, by at most 6 hours")
        return self


class IncidentPatch(BaseModel):
    title: str | None = Field(None, min_length=3, max_length=200)
    notes: str | None = Field(None, max_length=20_000)
    status: Literal["open", "closed"] | None = None


class IncidentOut(Out):
    id: str
    project_id: str
    title: str
    status: str
    source: str
    started_at: datetime
    ended_at: datetime
    notes: str


class Target(BaseModel):
    service: str | None = Field(None, max_length=80)
    name: str | None = Field(None, max_length=200)
    resource: str | None = Field(None, max_length=120)

    @model_validator(mode="after")
    def _something(self):
        if not (self.service or self.name or self.resource):
            raise ValueError("name a service, an operation or a resource")
        return self


class Change(BaseModel):
    type: Literal["fix", "fail", "timeout", "retry", "fallback", "latency"]
    target: Target
    ms: float | None = Field(None, gt=0, le=600_000)
    factor: float | None = Field(None, gt=0, le=1000)
    attempts: int | None = Field(None, ge=1, le=10)
    delay_ms: float | None = Field(None, ge=0, le=600_000)

    @model_validator(mode="after")
    def _complete(self):
        needed = {"timeout": ["ms"], "latency": ["factor"], "retry": ["attempts", "delay_ms"]}.get(
            self.type, []
        )
        if missing := [n for n in needed if getattr(self, n) is None]:
            raise ValueError(f"'{self.type}' needs {' and '.join(missing)}")
        return self


class ReplayIn(BaseModel):
    changes: list[Change] = Field(max_length=10)


class ReplayOut(Out):
    id: str
    incident_id: str
    changes: list[dict]
    status: str
    result: dict | None
    digest: str | None
    created_at: datetime
