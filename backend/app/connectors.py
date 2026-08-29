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

from .models import Record, utcnow
from .spec import AppSpecModel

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


class RestConnector(Connector):
    def __init__(self, app_spec: AppSpecModel) -> None:
        self.spec = app_spec
        self.ds = app_spec.datasource

    def _headers(self) -> dict[str, str]:
        token = os.environ.get(self.ds.auth_env, "") if self.ds.auth_env else ""
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _normalize(self, item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "id": str(item.get(self.ds.id_field, ""))}

    def list(self) -> list[dict[str, Any]]:
        resp = http_client().get(self.ds.url, headers=self._headers())
        resp.raise_for_status()
        body = resp.json()
        items = body.get("items", body) if isinstance(body, dict) else body
        return [self._normalize(i) for i in items]

    def get(self, record_id: str) -> dict[str, Any] | None:
        resp = http_client().get(f"{self.ds.url}/{record_id}", headers=self._headers())
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return self._normalize(resp.json())

    def update(self, record_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        resp = http_client().patch(
            f"{self.ds.url}/{record_id}", json=patch, headers=self._headers()
        )
        resp.raise_for_status()
        return self._normalize(resp.json())

    def create(self, data: dict[str, Any]) -> dict[str, Any]:
        resp = http_client().post(self.ds.url, json=data, headers=self._headers())
        resp.raise_for_status()
        return self._normalize(resp.json())


def connector_for(session: Session, app_spec: AppSpecModel, env: str) -> Connector:
    if app_spec.datasource.kind == "rest":
        return RestConnector(app_spec)
    return InternalConnector(session, app_spec, env)
