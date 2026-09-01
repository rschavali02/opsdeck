"""Data connectivity.

Two connectors ship: ``internal`` (platform-managed rows) and ``rest`` (an
existing HTTP service, with credentials referenced by env-var name so they never
land in a spec or in git). Adding a connector is a new subclass, not a change to
the renderer.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Connection, Record, utcnow
from .spec import AppSpecModel, DataSourceSpec

# Overridable so tests (and future service-mesh clients) can supply their own
# transport without the connector knowing about it.
_http_client: httpx.Client | None = None


def set_http_client(client: httpx.Client | None) -> None:
    global _http_client
    _http_client = client


def http_client() -> httpx.Client:
    return _http_client or httpx.Client(timeout=10.0)


class Connector:
    def list(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def get(self, record_id: str) -> dict[str, Any] | None:
        raise NotImplementedError

    def update(self, record_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class InternalConnector(Connector):
    def __init__(self, session: Session, app_spec: AppSpecModel, env: str) -> None:
        self.session = session
        self.spec = app_spec
        self.env = env

    def _row(self, record_id: str) -> Record | None:
        return self.session.scalars(
            select(Record).where(
                Record.app_id == self.spec.app_id,
                Record.env == self.env,
                Record.record_id == record_id,
            )
        ).first()

    def list(self) -> list[dict[str, Any]]:
        rows = self.session.scalars(
            select(Record).where(Record.app_id == self.spec.app_id, Record.env == self.env)
        ).all()
        return [{**r.data, "id": r.record_id} for r in rows]

    def get(self, record_id: str) -> dict[str, Any] | None:
        row = self._row(record_id)
        return {**row.data, "id": row.record_id} if row else None

    def update(self, record_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        row = self._row(record_id)
        if row is None:
            raise KeyError(record_id)
        row.data = {**row.data, **patch}
        row.updated_at = utcnow()
        self.session.flush()
        return {**row.data, "id": row.record_id}

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        record_id = str(data.get("id") or f"{self.spec.app_id}-{utcnow().timestamp():.0f}")
        payload = {k: v for k, v in data.items() if k != "id"}
        self.session.add(
            Record(app_id=self.spec.app_id, env=self.env, record_id=record_id, data=payload)
        )
        self.session.flush()
        return {**payload, "id": record_id}


def resolve_rest_target(session: Session, ds: DataSourceSpec) -> tuple[str, str]:
    """Turns a datasource into a concrete (url, auth env-var name).

    Apps that reference a connection inherit its base URL and credential, so
    re-pointing a service at a new host is one edit rather than thirteen.
    """
    if not ds.connection_id:
        return ds.url, ds.auth_env
    connection = session.get(Connection, ds.connection_id)
    if connection is None:
        raise KeyError(f"unknown connection '{ds.connection_id}'")
    return join_url(connection.base_url, ds.resource), ds.auth_env or connection.auth_env


def join_url(base: str, resource: str) -> str:
    if not resource:
        return base
    return f"{base.rstrip('/')}/{resource.lstrip('/')}"


class RestConnector(Connector):
    def __init__(self, app_spec: AppSpecModel, url: str = "", auth_env: str = "") -> None:
        self.spec = app_spec
        self.ds = app_spec.datasource
        self.url = url or self.ds.url
        self.auth_env = auth_env or self.ds.auth_env

    def _headers(self) -> dict[str, str]:
        return bearer_headers(self.auth_env)

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "id": str(item.get(self.ds.id_field, ""))}

    def list(self) -> list[dict[str, Any]]:
        items = fetch_rows(self.url, self.auth_env)
        return [self._normalize(i) for i in items]

    def get(self, record_id: str) -> dict[str, Any] | None:
        resp = http_client().get(f"{self.url}/{record_id}", headers=self._headers())
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return self._normalize(resp.json())

    def update(self, record_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        resp = http_client().patch(f"{self.url}/{record_id}", json=patch, headers=self._headers())
        resp.raise_for_status()
        return self._normalize(resp.json())

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        resp = http_client().post(self.url, json=data, headers=self._headers())
        resp.raise_for_status()
        return self._normalize(resp.json())


def bearer_headers(auth_env: str) -> dict[str, str]:
    token = os.environ.get(auth_env, "") if auth_env else ""
    return {"Authorization": f"Bearer {token}"} if token else {}


def fetch_rows(url: str, auth_env: str) -> list[dict[str, Any]]:
    """Reads a collection endpoint, tolerating both a bare list and the common
    ``{"items": [...]}`` envelope. Used by the connector and by the builder's
    schema preview, so what you see when designing is what the app will read."""
    resp = http_client().get(url, headers=bearer_headers(auth_env))
    resp.raise_for_status()
    body = resp.json()
    if isinstance(body, dict):
        envelopes = (body.get("items"), body.get("data"), body.get("results"))
        items = next((v for v in envelopes if v is not None), [body])
    else:
        items = body
    return [i for i in items if isinstance(i, dict)]


def connector_for(session: Session, app_spec: AppSpecModel, env: str) -> Connector:
    if app_spec.datasource.kind == "rest":
        url, auth_env = resolve_rest_target(session, app_spec.datasource)
        return RestConnector(app_spec, url=url, auth_env=auth_env)
    return InternalConnector(session, app_spec, env)
