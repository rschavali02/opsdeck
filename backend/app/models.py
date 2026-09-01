from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> dt.datetime:
    """Naive UTC, so a value round-tripped through SQLite hashes identically."""
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    email: Mapped[str] = mapped_column(String, unique=True)
    name: Mapped[str] = mapped_column(String)
    # Comma-separated role names, mirroring what an IdP group claim would carry.
    roles: Mapped[str] = mapped_column(String, default="")

    @property
    def role_list(self) -> list[str]:
        return [r for r in self.roles.split(",") if r]


class Grant(Base):
    """A single (role, app, permission) tuple. Permissions are 'view', 'edit',
    'admin', or 'act:<action_id>'."""

    __tablename__ = "grants"
    __table_args__ = (UniqueConstraint("role", "app_id", "permission"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String, index=True)
    app_id: Mapped[str] = mapped_column(String, index=True)
    permission: Mapped[str] = mapped_column(String)


class AppSpec(Base):
    """A versioned, environment-scoped declarative definition of an internal app.

    Editing a spec is a data change, not a deploy: the renderer reads the
    highest version for the requested environment at request time.
    """

    __tablename__ = "app_specs"
    __table_args__ = (UniqueConstraint("app_id", "env", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[str] = mapped_column(String, index=True)
    env: Mapped[str] = mapped_column(String, index=True)
    version: Mapped[int] = mapped_column(Integer)
    spec: Mapped[dict[str, Any]] = mapped_column(JSON)
    edited_by: Mapped[str] = mapped_column(String)
    note: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class AuditEvent(Base):
    """Append-only, hash-chained record of everything that happened.

    ``prev_hash``/``hash`` make silent deletion or back-dating detectable, which
    is what an auditor actually asks for during a SOC 2 or state exam.
    """

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, index=True)
    env: Mapped[str] = mapped_column(String, index=True)
    actor_id: Mapped[str] = mapped_column(String, index=True)
    actor_email: Mapped[str] = mapped_column(String)
    app_id: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[str] = mapped_column(String, default="")
    action: Mapped[str] = mapped_column(String, index=True)
    outcome: Mapped[str] = mapped_column(String, default="allowed")
    reason: Mapped[str] = mapped_column(Text, default="")
    before: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String, default="")
    hash: Mapped[str] = mapped_column(String, default="")


class Connection(Base):
    """A named, reusable data source registered once and referenced by many apps.

    The credential is stored as the *name* of an environment variable, never the
    secret itself, so a connection is safe to list, audit, and diff.
    """

    __tablename__ = "connections"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String, default="rest")
    base_url: Mapped[str] = mapped_column(String, default="")
    auth_env: Mapped[str] = mapped_column(String, default="")
    note: Mapped[str] = mapped_column(String, default="")
    created_by: Mapped[str] = mapped_column(String, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow)


class Record(Base):
    """Row storage for apps backed by the internal datasource.

    A single table keyed by (app_id, env, record_id) keeps the prototype simple;
    in production each app spec would map to a real table or an upstream API.
    """

    __tablename__ = "records"
    __table_args__ = (UniqueConstraint("app_id", "env", "record_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app_id: Mapped[str] = mapped_column(String, index=True)
    env: Mapped[str] = mapped_column(String, index=True)
    record_id: Mapped[str] = mapped_column(String, index=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
