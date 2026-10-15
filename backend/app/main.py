from __future__ import annotations

import csv
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, builder, rbac
from .connectors import bearer_headers, connector_for, fetch_rows, http_client, join_url
from .db import get_session, init_db
from .models import AppSpec, AuditEvent, Connection, Grant, Record, User
from .spec import AppSpecModel, validate_spec

ENVS = ("dev", "prod")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="Opsdeck", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def current_user(
    session: Session = Depends(get_session),
    x_opsdeck_user: str = Header(default=""),
) -> User:
    """Stands in for the IdP. In production this is an OIDC token and the roles
    come from the group claim; everything downstream is unchanged."""
    if not x_opsdeck_user:
        raise HTTPException(status_code=401, detail="missing X-Opsdeck-User header")
    user = session.scalars(select(User).where(User.email == x_opsdeck_user)).first()
    if user is None:
        raise HTTPException(status_code=401, detail="unknown user")
    return user


def require_env(env: str = Query(default="prod")) -> str:
    if env not in ENVS:
        raise HTTPException(status_code=400, detail=f"env must be one of {ENVS}")
    return env


def load_spec(session: Session, app_id: str, env: str) -> tuple[AppSpecModel, AppSpec]:
    row = session.scalars(
        select(AppSpec)
        .where(AppSpec.app_id == app_id, AppSpec.env == env)
        .order_by(AppSpec.version.desc())
        .limit(1)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail=f"app '{app_id}' not published to {env}")
    return validate_spec(row.spec), row


def redact(spec: AppSpecModel, data: dict[str, Any], perms: set[str]) -> dict[str, Any]:
    if rbac.has(perms, "view_sensitive"):
        return data
    fields = spec.field_map()
    return {
        k: ("[redacted]" if k in fields and fields[k].sensitive and v not in (None, "") else v)
        for k, v in data.items()
    }


def sort_key(value: Any) -> tuple[int, float, str]:
    """Numbers sort numerically; anything else falls back to its text form."""
    if value is None or value == "":
        return (0, 0.0, "")
    if isinstance(value, bool):
        return (2, 0.0, str(value))
    try:
        return (1, float(value), "")
    except (TypeError, ValueError):
        return (2, 0.0, str(value))


def action_available(spec_action: Any, record: dict[str, Any], user: User) -> tuple[bool, str]:
    for key, value in spec_action.when.items():
        if record.get(key) != value:
            return False, f"requires {key} = {value}"
    if spec_action.four_eyes and record.get("last_actor_email") == user.email:
        return False, "four-eyes: you made the previous change on this record"
    return True, ""


# --------------------------------------------------------------------------
# Identity
# --------------------------------------------------------------------------


@app.get("/api/me")
def me(
    session: Session = Depends(get_session), user: User = Depends(current_user)
) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "roles": user.role_list,
        "capabilities": {
            "create_app": rbac.can(session, user, rbac.CREATE_APP),
            "manage_connections": rbac.can(session, user, rbac.MANAGE_CONNECTIONS),
        },
    }


@app.get("/api/users")
def list_users(session: Session = Depends(get_session)) -> list[dict[str, Any]]:
    """Demo affordance: lets the UI switch personas without a real IdP."""
    users = session.scalars(select(User).order_by(User.name)).all()
    return [{"email": u.email, "name": u.name, "roles": u.role_list} for u in users]


# --------------------------------------------------------------------------
# Apps and records
# --------------------------------------------------------------------------


@app.get("/api/apps")
def list_apps(
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> list[dict[str, Any]]:
    allowed = rbac.visible_apps(session, user)
    rows = session.scalars(select(AppSpec).where(AppSpec.env == env)).all()
    latest: dict[str, AppSpec] = {}
    for row in rows:
        if row.app_id not in latest or row.version > latest[row.app_id].version:
            latest[row.app_id] = row
    out = []
    for app_id, row in sorted(latest.items()):
        if allowed is not None and app_id not in allowed:
            continue
        spec = validate_spec(row.spec)
        out.append(
            {
                "app_id": app_id,
                "name": spec.name,
                "description": spec.description,
                "icon": spec.icon,
                "version": row.version,
                "permissions": sorted(rbac.permissions_for(session, user, app_id)),
            }
        )
    return out


@app.get("/api/apps/{app_id}")
def get_app(
    app_id: str,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    spec, row = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    if not rbac.has(perms, "view"):
        audit.record(
            session,
            env=env,
            actor_id=user.id,
            actor_email=user.email,
            app_id=app_id,
            action="app.open",
            outcome="denied",
        )
        session.commit()
        raise HTTPException(status_code=403, detail="no access to this app")
    return {
        "spec": spec.model_dump(),
        "version": row.version,
        "env": env,
        "permissions": sorted(perms),
    }


@app.get("/api/apps/{app_id}/records")
def list_records(
    app_id: str,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
    q: str = Query(default=""),
) -> dict[str, Any]:
    spec, _ = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    if not rbac.has(perms, "view"):
        raise HTTPException(status_code=403, detail="no access to this app")
    rows = connector_for(session, spec, env).list()
    if q:
        needle = q.lower()
        rows = [r for r in rows if needle in " ".join(str(v) for v in r.values()).lower()]
    if spec.default_sort:
        key = spec.default_sort.lstrip("-")
        rows.sort(key=lambda r: sort_key(r.get(key)), reverse=spec.default_sort.startswith("-"))
    return {"items": [redact(spec, r, perms) for r in rows], "count": len(rows)}


@app.get("/api/apps/{app_id}/records/{record_id}")
def get_record(
    app_id: str,
    record_id: str,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    spec, _ = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    if not rbac.has(perms, "view"):
        raise HTTPException(status_code=403, detail="no access to this app")
    record = connector_for(session, spec, env).get(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="record not found")
    if any(f.sensitive for f in spec.fields):
        audit.record(
            session,
            env=env,
            actor_id=user.id,
            actor_email=user.email,
            app_id=app_id,
            record_id=record_id,
            action="record.view",
        )
        session.commit()
    actions = []
    for spec_action in spec.actions:
        allowed = rbac.has(perms, spec_action.required_permission())
        available, why = action_available(spec_action, record, user)
        actions.append(
            {
                **spec_action.model_dump(),
                "enabled": allowed and available,
                "disabled_reason": ("" if allowed else "not permitted for your role") or why,
            }
        )
    return {"record": redact(spec, record, perms), "actions": actions}


class ActionRequest(BaseModel):
    reason: str = ""
    values: dict[str, Any] = {}


@app.post("/api/apps/{app_id}/records/{record_id}/actions/{action_id}")
def run_action(
    app_id: str,
    record_id: str,
    action_id: str,
    body: ActionRequest,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    spec, _ = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    spec_action = spec.action(action_id)
    if spec_action is None:
        raise HTTPException(status_code=404, detail="unknown action")

    def deny(detail: str, status: int = 403) -> HTTPException:
        audit.record(
            session,
            env=env,
            actor_id=user.id,
            actor_email=user.email,
            app_id=app_id,
            record_id=record_id,
            action=f"action.{action_id}",
            outcome="denied",
            reason=detail,
        )
        session.commit()
        return HTTPException(status_code=status, detail=detail)

    if not rbac.has(perms, spec_action.required_permission()):
        raise deny(f"role lacks '{spec_action.required_permission()}' on {app_id}")

    connector = connector_for(session, spec, env)
    before = connector.get(record_id)
    if before is None:
        raise HTTPException(status_code=404, detail="record not found")

    available, why = action_available(spec_action, before, user)
    if not available:
        raise deny(why, status=409)
    if spec_action.requires_reason and not body.reason.strip():
        raise deny("this action requires a written reason", status=400)

    editable = {f.name for f in spec.fields if not f.readonly}
    patch: dict[str, Any] = {**spec_action.sets}
    patch.update({k: v for k, v in body.values.items() if k in editable})
    patch["last_actor_email"] = user.email
    after = connector.update(record_id, patch)

    audit.record(
        session,
        env=env,
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        record_id=record_id,
        action=f"action.{action_id}",
        reason=body.reason,
        before=redact(spec, before, set()),
        after=redact(spec, after, set()),
    )
    session.commit()
    return {"record": redact(spec, after, perms)}


class PatchRequest(BaseModel):
    values: dict[str, Any]
    reason: str = ""


@app.patch("/api/apps/{app_id}/records/{record_id}")
def patch_record(
    app_id: str,
    record_id: str,
    body: PatchRequest,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    spec, _ = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    if not rbac.has(perms, "edit"):
        raise HTTPException(status_code=403, detail="no edit permission on this app")
    connector = connector_for(session, spec, env)
    before = connector.get(record_id)
    if before is None:
        raise HTTPException(status_code=404, detail="record not found")
    editable = {f.name for f in spec.fields if not f.readonly}
    patch = {k: v for k, v in body.values.items() if k in editable}
    patch["last_actor_email"] = user.email
    after = connector.update(record_id, patch)
    audit.record(
        session,
        env=env,
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        record_id=record_id,
        action="record.edit",
        reason=body.reason,
        before=redact(spec, before, set()),
        after=redact(spec, after, set()),
    )
    session.commit()
    return {"record": redact(spec, after, perms)}


class CreateRecordRequest(BaseModel):
    values: dict[str, Any]
    reason: str = ""


@app.post("/api/apps/{app_id}/records")
def create_record(
    app_id: str,
    body: CreateRecordRequest,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Adding a row is a normal, audited platform operation — an app authored in
    the builder is usable the moment it exists, without a data-loading script."""
    spec, _ = load_spec(session, app_id, env)
    perms = rbac.permissions_for(session, user, app_id)
    if not rbac.has(perms, "edit"):
        raise HTTPException(status_code=403, detail="no edit permission on this app")
    known = {f.name for f in spec.fields}
    values = {k: v for k, v in body.values.items() if k in known}
    missing = [
        f.name for f in spec.fields if f.required and not str(values.get(f.name, "")).strip()
    ]
    if missing:
        raise HTTPException(status_code=400, detail=f"missing required fields: {missing}")
    values["last_actor_email"] = user.email
    created = connector_for(session, spec, env).create(values)
    audit.record(
        session,
        env=env,
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        record_id=str(created.get("id", "")),
        action="record.create",
        reason=body.reason,
        after=redact(spec, created, set()),
    )
    session.commit()
    return {"record": redact(spec, created, perms)}


# --------------------------------------------------------------------------
# Audit
# --------------------------------------------------------------------------


@app.get("/api/audit")
def list_audit(
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
    app_id: str = Query(default=""),
    record_id: str = Query(default=""),
    env: str = Query(default=""),
    limit: int = Query(default=200, le=1000),
) -> dict[str, Any]:
    allowed = rbac.visible_apps(session, user)
    stmt = select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)
    if app_id:
        stmt = stmt.where(AuditEvent.app_id == app_id)
    if record_id:
        stmt = stmt.where(AuditEvent.record_id == record_id)
    if env:
        stmt = stmt.where(AuditEvent.env == env)
    events = session.scalars(stmt).all()
    items = [
        {
            "id": e.id,
            "ts": e.ts.isoformat(),
            "env": e.env,
            "actor": e.actor_email,
            "app_id": e.app_id,
            "record_id": e.record_id,
            "action": e.action,
            "outcome": e.outcome,
            "reason": e.reason,
            "changes": audit.diff(e.before, e.after),
            "hash": e.hash[:12],
        }
        for e in events
        if allowed is None or e.app_id in allowed or e.app_id == "platform"
    ]
    return {"items": items}


@app.get("/api/audit/verify")
def verify_audit(
    session: Session = Depends(get_session), user: User = Depends(current_user)
) -> dict[str, Any]:
    return audit.verify_chain(session)


# --------------------------------------------------------------------------
# Admin: spec editing, promotion, rollback, access grants
# --------------------------------------------------------------------------


def require_app_admin(session: Session, user: User, app_id: str) -> None:
    perms = rbac.permissions_for(session, user, app_id)
    if not (rbac.has(perms, "admin") or "*" in perms):
        raise HTTPException(status_code=403, detail="app admin permission required")


class SpecUpdate(BaseModel):
    spec: dict[str, Any]
    note: str = ""


@app.get("/api/admin/apps/{app_id}/versions")
def spec_versions(
    app_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    require_app_admin(session, user, app_id)
    rows = session.scalars(
        select(AppSpec).where(AppSpec.app_id == app_id).order_by(AppSpec.id.desc())
    ).all()
    return {
        "items": [
            {
                "id": r.id,
                "env": r.env,
                "version": r.version,
                "edited_by": r.edited_by,
                "note": r.note,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


def next_version(session: Session, app_id: str, env: str) -> int:
    row = session.scalars(
        select(AppSpec)
        .where(AppSpec.app_id == app_id, AppSpec.env == env)
        .order_by(AppSpec.version.desc())
        .limit(1)
    ).first()
    return (row.version + 1) if row else 1


@app.put("/api/admin/apps/{app_id}/spec")
def update_spec(
    app_id: str,
    body: SpecUpdate,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Edits always land in dev. Getting to prod requires an explicit promote,
    which is the environment separation Power Apps solutions give you."""
    require_app_admin(session, user, app_id)
    parsed = parse_spec_or_422({**body.spec, "app_id": app_id})
    _, previous = load_spec(session, app_id, "dev")
    version = next_version(session, app_id, "dev")
    session.add(
        AppSpec(
            app_id=app_id,
            env="dev",
            version=version,
            spec=parsed.model_dump(),
            edited_by=user.email,
            note=body.note,
        )
    )
    audit.record(
        session,
        env="dev",
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        action="spec.edit",
        reason=body.note,
        before={"version": previous.version},
        after={"version": version},
    )
    session.commit()
    return {"env": "dev", "version": version}


@app.post("/api/admin/apps/{app_id}/promote")
def promote_spec(
    app_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    require_app_admin(session, user, app_id)
    dev_spec, dev_row = load_spec(session, app_id, "dev")
    version = next_version(session, app_id, "prod")
    session.add(
        AppSpec(
            app_id=app_id,
            env="prod",
            version=version,
            spec=dev_spec.model_dump(),
            edited_by=user.email,
            note=f"promoted from dev v{dev_row.version}",
        )
    )
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        action="spec.promote",
        after={"from_dev_version": dev_row.version, "prod_version": version},
    )
    session.commit()
    return {"env": "prod", "version": version}


@app.post("/api/admin/apps/{app_id}/rollback")
def rollback_spec(
    app_id: str,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Re-publishes the previous version as a new version; history is never
    rewritten."""
    require_app_admin(session, user, app_id)
    rows = session.scalars(
        select(AppSpec)
        .where(AppSpec.app_id == app_id, AppSpec.env == env)
        .order_by(AppSpec.version.desc())
        .limit(2)
    ).all()
    if len(rows) < 2:
        raise HTTPException(status_code=409, detail="nothing to roll back to")
    target = rows[1]
    version = next_version(session, app_id, env)
    session.add(
        AppSpec(
            app_id=app_id,
            env=env,
            version=version,
            spec=target.spec,
            edited_by=user.email,
            note=f"rollback to v{target.version}",
        )
    )
    audit.record(
        session,
        env=env,
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        action="spec.rollback",
        after={"restored_version": target.version, "new_version": version},
    )
    session.commit()
    return {"env": env, "version": version, "restored_from": target.version}


@app.get("/api/admin/grants")
def list_grants(
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
    app_id: str = Query(default=""),
) -> dict[str, Any]:
    if rbac.PLATFORM_ADMIN not in user.role_list:
        if not app_id:
            raise HTTPException(status_code=403, detail="platform admin required")
        require_app_admin(session, user, app_id)
    stmt = select(Grant).order_by(Grant.app_id, Grant.role)
    if app_id:
        stmt = stmt.where(Grant.app_id == app_id)
    rows = session.scalars(stmt).all()
    return {
        "items": [
            {"id": g.id, "role": g.role, "app_id": g.app_id, "permission": g.permission}
            for g in rows
        ]
    }


class GrantRequest(BaseModel):
    role: str
    app_id: str
    permission: str


@app.post("/api/admin/grants")
def add_grant(
    body: GrantRequest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    require_app_admin(session, user, body.app_id)
    existing = session.scalars(
        select(Grant).where(
            Grant.role == body.role,
            Grant.app_id == body.app_id,
            Grant.permission == body.permission,
        )
    ).first()
    if existing is None:
        session.add(Grant(role=body.role, app_id=body.app_id, permission=body.permission))
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=body.app_id,
        action="grant.add",
        after=body.model_dump(),
    )
    session.commit()
    return {"ok": True}


@app.delete("/api/admin/grants/{grant_id}")
def remove_grant(
    grant_id: int,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    grant = session.get(Grant, grant_id)
    if grant is None:
        raise HTTPException(status_code=404, detail="grant not found")
    require_app_admin(session, user, grant.app_id)
    payload = {"role": grant.role, "app_id": grant.app_id, "permission": grant.permission}
    session.delete(grant)
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=grant.app_id,
        action="grant.remove",
        before=payload,
    )
    session.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# Authoring: templates, schema inference, app creation, data import
# --------------------------------------------------------------------------


def require_capability(session: Session, user: User, capability: str, app_id: str = "") -> None:
    if rbac.can(session, user, capability):
        return
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id or rbac.PLATFORM_SCOPE,
        action=f"platform.{capability}",
        outcome="denied",
        reason=f"role lacks '{capability}'",
    )
    session.commit()
    raise HTTPException(status_code=403, detail=f"'{capability}' permission required")


@app.get("/api/admin/templates")
def list_templates(user: User = Depends(current_user)) -> dict[str, Any]:
    """Starter shapes for a new app. A template is a spec fragment, so choosing
    one is a head start, not a fork in the road."""
    return {"items": builder.TEMPLATES}


class InferRequest(BaseModel):
    """Either pasted sample data, or a live read of a registered connection."""

    sample_text: str = ""
    connection_id: str = ""
    resource: str = ""
    url: str = ""
    auth_env: str = ""


@app.post("/api/admin/schema/infer")
def infer_schema(
    body: InferRequest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Turns real data into a proposed app shape: typed fields, sensible list
    columns, filters on the enum-looking ones, and PII flagged by default."""
    require_capability(session, user, rbac.CREATE_APP)
    rows = read_sample(session, body)
    if not rows:
        raise HTTPException(status_code=400, detail="no rows found in the sample")
    return builder.infer_schema(rows)


def read_sample(session: Session, body: InferRequest) -> list[dict[str, Any]]:
    if body.sample_text.strip():
        try:
            return builder.parse_sample(body.sample_text)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(status_code=400, detail=f"could not parse sample: {exc}") from exc
    url, auth_env = body.url, body.auth_env
    if body.connection_id:
        connection = session.get(Connection, body.connection_id)
        if connection is None:
            raise HTTPException(status_code=404, detail="unknown connection")
        url = join_url(connection.base_url, body.resource)
        auth_env = auth_env or connection.auth_env
    if not url:
        raise HTTPException(status_code=400, detail="provide sample data, a connection, or a url")
    try:
        return fetch_rows(url, auth_env)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"could not read {url}: {exc}") from exc


class DraftRequest(InferRequest):
    """Everything the wizard knows after the first two steps."""

    name: str
    app_id: str = ""
    description: str = ""
    owner_role: str = ""
    template_id: str = "blank"
    kind: str = "internal"


@app.post("/api/admin/apps/draft")
def draft_app(
    body: DraftRequest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Assembles a complete, editable spec from a template plus whatever data
    the author pointed at. The wizard stays a thin caller: the same helpers
    back any other entry point, including asking Devin for an app."""
    require_capability(session, user, rbac.CREATE_APP)
    rows: list[dict[str, Any]] = []
    if body.sample_text.strip() or body.connection_id or body.url:
        rows = read_sample(session, body)
    datasource: dict[str, Any] = {"kind": body.kind}
    if body.kind == "rest":
        datasource |= {
            "connection_id": body.connection_id,
            "resource": body.resource,
            "url": body.url,
            "auth_env": body.auth_env,
        }
    spec = builder.draft_spec(
        app_id=builder.slugify(body.app_id or body.name),
        name=body.name,
        description=body.description,
        owner_role=body.owner_role,
        template_id=body.template_id,
        rows=rows,
        datasource=datasource,
    )
    return {"spec": spec, "sample": rows[:5], "rows": rows}


class CreateAppRequest(BaseModel):
    spec: dict[str, Any]
    # Extra (role, permission) pairs beyond the owner role's defaults.
    grants: list[dict[str, str]] = []
    rows: list[dict[str, Any]] = []
    publish_to_prod: bool = False
    note: str = "created in the app builder"


@app.post("/api/admin/apps")
def create_app(
    body: CreateAppRequest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Creates an app from a spec. This is the whole of "deploying" app #14:
    one audited row, no build, no service, no new on-call surface."""
    require_capability(session, user, rbac.CREATE_APP)
    parsed = parse_spec_or_422(body.spec)
    taken = session.scalars(select(AppSpec).where(AppSpec.app_id == parsed.app_id).limit(1)).first()
    if taken is not None:
        raise HTTPException(status_code=409, detail=f"app '{parsed.app_id}' already exists")
    if parsed.datasource.kind == "rest" and parsed.datasource.connection_id:
        if session.get(Connection, parsed.datasource.connection_id) is None:
            raise HTTPException(status_code=400, detail="unknown connection on the datasource")

    envs = ["dev", "prod"] if body.publish_to_prod else ["dev"]
    for env in envs:
        session.add(
            AppSpec(
                app_id=parsed.app_id,
                env=env,
                version=1,
                spec=parsed.model_dump(),
                edited_by=user.email,
                note=body.note,
            )
        )

    for role, permission in owner_grants(parsed, body.grants):
        exists = session.scalars(
            select(Grant).where(
                Grant.role == role, Grant.app_id == parsed.app_id, Grant.permission == permission
            )
        ).first()
        if exists is None:
            session.add(Grant(role=role, app_id=parsed.app_id, permission=permission))

    imported = 0
    if body.rows and parsed.datasource.kind == "internal":
        for env in envs:
            imported += load_rows(session, parsed, env, body.rows)

    audit.record(
        session,
        env="dev",
        actor_id=user.id,
        actor_email=user.email,
        app_id=parsed.app_id,
        action="app.create",
        reason=body.note,
        after={
            "name": parsed.name,
            "envs": envs,
            "datasource": parsed.datasource.kind,
            "connection_id": parsed.datasource.connection_id,
            "fields": len(parsed.fields),
            "actions": [a.id for a in parsed.actions],
            "owner_role": parsed.owner_role,
            "rows_imported": imported,
        },
    )
    session.commit()
    return {"app_id": parsed.app_id, "envs": envs, "version": 1, "rows_imported": imported}


def parse_spec_or_422(raw: dict[str, Any]) -> AppSpecModel:
    try:
        return validate_spec(raw)
    except ValidationError as exc:
        problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise HTTPException(status_code=422, detail="; ".join(problems)) from exc


def owner_grants(spec: AppSpecModel, extra: list[dict[str, str]]) -> list[tuple[str, str]]:
    """A new app is not born open: the owner role gets the app, everyone else
    gets nothing until someone grants it."""
    pairs: list[tuple[str, str]] = []
    if spec.owner_role:
        pairs += [(spec.owner_role, p) for p in ("view", "edit", "admin")]
        pairs += [(spec.owner_role, a.required_permission()) for a in spec.actions]
    pairs += [
        (g["role"], g["permission"]) for g in extra if g.get("role") and g.get("permission")
    ]
    return pairs


def load_rows(
    session: Session, spec: AppSpecModel, env: str, rows: list[dict[str, Any]]
) -> int:
    known = {f.name for f in spec.fields}
    id_field = spec.datasource.id_field or "id"
    count = 0
    for index, row in enumerate(rows, start=1):
        record_id = str(row.get("id") or row.get(id_field) or f"{spec.app_id}-{index}")
        data = {k: v for k, v in row.items() if k in known and k != "id"}
        data.setdefault("last_actor_email", "")
        existing = session.scalars(
            select(Record).where(
                Record.app_id == spec.app_id, Record.env == env, Record.record_id == record_id
            )
        ).first()
        if existing is not None:
            existing.data = {**existing.data, **data}
        else:
            session.add(Record(app_id=spec.app_id, env=env, record_id=record_id, data=data))
        count += 1
    return count


class ImportRequest(BaseModel):
    rows: list[dict[str, Any]]
    sample_text: str = ""
    note: str = ""


@app.post("/api/admin/apps/{app_id}/import")
def import_rows(
    app_id: str,
    body: ImportRequest,
    env: str = Depends(require_env),
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Bulk-loads rows into an internally stored app — the 'bring your
    spreadsheet' path, audited as one event with a row count."""
    require_app_admin(session, user, app_id)
    spec, _ = load_spec(session, app_id, env)
    if spec.datasource.kind != "internal":
        raise HTTPException(status_code=400, detail="this app reads from an upstream service")
    rows = body.rows
    if not rows and body.sample_text.strip():
        try:
            rows = builder.parse_sample(body.sample_text)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(status_code=400, detail=f"could not parse rows: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=400, detail="no rows to import")
    count = load_rows(session, spec, env, rows)
    audit.record(
        session,
        env=env,
        actor_id=user.id,
        actor_email=user.email,
        app_id=app_id,
        action="record.import",
        reason=body.note,
        after={"rows": count},
    )
    session.commit()
    return {"imported": count, "env": env}


# --------------------------------------------------------------------------
# Data connections
# --------------------------------------------------------------------------


def connection_view(connection: Connection) -> dict[str, Any]:
    return {
        "id": connection.id,
        "name": connection.name,
        "kind": connection.kind,
        "base_url": connection.base_url,
        "auth_env": connection.auth_env,
        # Whether the referenced env var is present here — never its value.
        "credential_present": bool(connection.auth_env and os.environ.get(connection.auth_env)),
        "note": connection.note,
        "created_by": connection.created_by,
        "created_at": connection.created_at.isoformat(),
    }


@app.get("/api/connections")
def list_connections(
    session: Session = Depends(get_session), user: User = Depends(current_user)
) -> dict[str, Any]:
    rows = session.scalars(select(Connection).order_by(Connection.name)).all()
    used: dict[str, list[str]] = {}
    for spec_row in session.scalars(select(AppSpec).where(AppSpec.env == "dev")).all():
        connection_id = (spec_row.spec.get("datasource") or {}).get("connection_id")
        if connection_id:
            apps = used.setdefault(connection_id, [])
            if spec_row.app_id not in apps:
                apps.append(spec_row.app_id)
    return {
        "items": [{**connection_view(c), "used_by": used.get(c.id, [])} for c in rows],
    }


class ConnectionRequest(BaseModel):
    name: str
    id: str = ""
    kind: str = "rest"
    base_url: str = ""
    auth_env: str = ""
    note: str = ""


@app.post("/api/connections")
def create_connection(
    body: ConnectionRequest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    require_capability(session, user, rbac.MANAGE_CONNECTIONS)
    if body.kind != "rest":
        raise HTTPException(status_code=400, detail="only 'rest' connections exist today")
    if not body.base_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="base_url must be an http(s) URL")
    connection_id = builder.slugify(body.id or body.name, fallback="conn")
    if session.get(Connection, connection_id) is not None:
        raise HTTPException(status_code=409, detail=f"connection '{connection_id}' already exists")
    session.add(
        Connection(
            id=connection_id,
            name=body.name,
            kind=body.kind,
            base_url=body.base_url.rstrip("/"),
            auth_env=body.auth_env,
            note=body.note,
            created_by=user.email,
        )
    )
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=rbac.PLATFORM_SCOPE,
        action="connection.create",
        after={
            "id": connection_id,
            "base_url": body.base_url,
            "auth_env": body.auth_env,
        },
    )
    session.commit()
    return {"id": connection_id}


class ConnectionTest(BaseModel):
    resource: str = ""


@app.post("/api/connections/{connection_id}/test")
def test_connection(
    connection_id: str,
    body: ConnectionTest,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Reads the endpoint the app will read, with the credential the app will
    use, and reports what came back — so 'it works' is observed, not assumed."""
    require_capability(session, user, rbac.MANAGE_CONNECTIONS)
    connection = session.get(Connection, connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="unknown connection")
    url = join_url(connection.base_url, body.resource)
    try:
        response = http_client().get(url, headers=bearer_headers(connection.auth_env))
    except httpx.HTTPError as exc:
        return {"ok": False, "url": url, "error": str(exc)}
    rows = fetch_rows(url, connection.auth_env) if response.status_code < 400 else []
    return {
        "ok": response.status_code < 400,
        "url": url,
        "status": response.status_code,
        "rows": len(rows),
        "sample": rows[:3],
    }


@app.delete("/api/connections/{connection_id}")
def delete_connection(
    connection_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    require_capability(session, user, rbac.MANAGE_CONNECTIONS)
    connection = session.get(Connection, connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="unknown connection")
    in_use = [
        row.app_id
        for row in session.scalars(select(AppSpec)).all()
        if (row.spec.get("datasource") or {}).get("connection_id") == connection_id
    ]
    if in_use:
        raise HTTPException(status_code=409, detail=f"still used by {sorted(set(in_use))}")
    session.delete(connection)
    audit.record(
        session,
        env="prod",
        actor_id=user.id,
        actor_email=user.email,
        app_id=rbac.PLATFORM_SCOPE,
        action="connection.delete",
        before={"id": connection_id, "base_url": connection.base_url},
    )
    session.commit()
    return {"ok": True}


# --------------------------------------------------------------------------
# Stand-in for an existing internal service, used by the 'rest' connector demo
# --------------------------------------------------------------------------

_EXTERNAL_FLAGS: dict[str, dict[str, Any]] = {}


def _seed_external() -> None:
    if _EXTERNAL_FLAGS:
        return
    for key, enabled, rollout, owner in [
        ("instant_payouts", True, 100, "payments@example.com"),
        ("new_kyc_vendor", False, 0, "risk@example.com"),
        ("ledger_v2_reads", True, 25, "core@example.com"),
        ("merchant_dashboard_beta", False, 10, "growth@example.com"),
    ]:
        _EXTERNAL_FLAGS[key] = {
            "key": key,
            "enabled": enabled,
            "rollout_pct": rollout,
            "owner": owner,
            "environment": "prod",
            "last_actor_email": "",
        }


@app.get("/demo/flag-service/flags")
def external_flags() -> dict[str, Any]:
    _seed_external()
    return {"items": list(_EXTERNAL_FLAGS.values())}


@app.get("/demo/flag-service/flags/{key}")
def external_flag(key: str) -> dict[str, Any]:
    _seed_external()
    if key not in _EXTERNAL_FLAGS:
        raise HTTPException(status_code=404, detail="no such flag")
    return _EXTERNAL_FLAGS[key]


@app.patch("/demo/flag-service/flags/{key}")
def patch_external_flag(key: str, patch: dict[str, Any]) -> dict[str, Any]:
    _seed_external()
    if key not in _EXTERNAL_FLAGS:
        raise HTTPException(status_code=404, detail="no such flag")
    _EXTERNAL_FLAGS[key].update(patch)
    return _EXTERNAL_FLAGS[key]


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}
