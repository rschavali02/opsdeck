"""Hash-chained audit log.

Every request that reads sensitive data, changes data, or is denied by RBAC
writes one event. Each event hashes its own content plus the previous event's
hash, so removing or editing history breaks the chain and ``verify_chain``
reports exactly where.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuditEvent


def _digest(event: AuditEvent) -> str:
    payload = json.dumps(
        {
            "ts": event.ts.isoformat(),
            "env": event.env,
            "actor_id": event.actor_id,
            "app_id": event.app_id,
            "record_id": event.record_id,
            "action": event.action,
            "outcome": event.outcome,
            "reason": event.reason,
            "before": event.before,
            "after": event.after,
            "prev_hash": event.prev_hash,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def record(
    session: Session,
    *,
    env: str,
    actor_id: str,
    actor_email: str,
    app_id: str,
    action: str,
    record_id: str = "",
    outcome: str = "allowed",
    reason: str = "",
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditEvent:
    prev = session.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1)).first()
    event = AuditEvent(
        env=env,
        actor_id=actor_id,
        actor_email=actor_email,
        app_id=app_id,
        record_id=record_id,
        action=action,
        outcome=outcome,
        reason=reason,
        before=before,
        after=after,
        prev_hash=prev.hash if prev else "",
    )
    session.add(event)
    session.flush()
    event.hash = _digest(event)
    session.flush()
    return event


def verify_chain(session: Session) -> dict[str, Any]:
    events = session.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    prev_hash = ""
    for event in events:
        if event.prev_hash != prev_hash or event.hash != _digest(event):
            return {"valid": False, "checked": len(events), "broken_at": event.id}
        prev_hash = event.hash
    return {"valid": True, "checked": len(events), "broken_at": None}


def diff(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, Any]:
    before = before or {}
    after = after or {}
    keys = set(before) | set(after)
    return {
        k: {"from": before.get(k), "to": after.get(k)}
        for k in sorted(keys)
        if before.get(k) != after.get(k)
    }
