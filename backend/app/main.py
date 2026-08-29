from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, rbac
from .connectors import connector_for
from .db import get_session, init_db
from .models import AppSpec, AuditEvent, Grant, User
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
def me(user: User = Depends(current_user)) -> dict[str, Any]:
    return {"id": user.id, "email": user.email, "name": user.name, "roles": user.role_list}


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
        rows.sort(key=lambda r: str(r.get(key, "")), reverse=spec.default_sort.startswith("-"))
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
    try:
        parsed = validate_spec({**body.spec, "app_id": app_id})
    except ValidationError as exc:
        problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
        raise HTTPException(status_code=422, detail="; ".join(problems)) from exc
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
