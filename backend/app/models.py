from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, JSONType, UTCDateTime, new_id, utcnow


class Row:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class User(Row, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), default="developer")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Project(Row, Base):
    __tablename__ = "projects"
    name: Mapped[str] = mapped_column(String(120))


class Membership(Row, Base):
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("project_id", "user_id"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # member, owner


class IngestKey(Row, Base):
    """Write-only: a leaked key can add events but never read any."""

    __tablename__ = "ingest_keys"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    hint: Mapped[str] = mapped_column(String(12))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Event(Base):
    """One thing that happened in one service. Append-only: the log is the source of truth, and
    timelines, incidents and replays are all derived from it."""

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_project_ts", "project_id", "ts"),
        Index("ix_events_project_trace", "project_id", "trace_id"),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # span id, chosen by the sender
    ts: Mapped[datetime] = mapped_column(UTCDateTime)  # start, by the sender's clock
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    service: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(12))  # request, call, db, cache, publish, job, task, log
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(5), default="ok")  # ok, error
    error: Mapped[str | None] = mapped_column(Text)
    resource: Mapped[str | None] = mapped_column(String(120))  # "redis", "postgres:orders", "payment-api"
    trace_id: Mapped[str] = mapped_column(String(64))
    parent_id: Mapped[str | None] = mapped_column(String(64))
    message_id: Mapped[str | None] = mapped_column(String(64))  # joins a publish to the job it started
    side_effect: Mapped[bool] = mapped_column(Boolean, default=False)  # email sent, card charged
    attributes: Mapped[dict] = mapped_column(JSONType, default=dict)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Incident(Row, Base):
    __tablename__ = "incidents"
    __table_args__ = (Index("ix_incidents_project_started", "project_id", "started_at"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="open")  # open, closed
    source: Mapped[str] = mapped_column(String(10), default="detected")  # detected, manual
    started_at: Mapped[datetime] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime] = mapped_column(UTCDateTime)  # last failure seen so far
    notes: Mapped[str] = mapped_column(Text, default="")


class Replay(Row, Base):
    __tablename__ = "replays"
    incident_id: Mapped[str] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changes: Mapped[list] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(10), default="queued")  # queued, done, failed
    result: Mapped[dict | None] = mapped_column(JSONType)
    digest: Mapped[str | None] = mapped_column(String(64))  # same events + same changes = same digest
