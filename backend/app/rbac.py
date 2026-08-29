"""Role-based access control.

Permissions are granted per (role, app, permission) rather than per user, so
access reviews are a table an auditor can read. ``platform_admin`` is the only
implicit superuser and is itself audited on every call.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Grant, User

PLATFORM_ADMIN = "platform_admin"


def permissions_for(session: Session, user: User, app_id: str) -> set[str]:
    if PLATFORM_ADMIN in user.role_list:
        return {"*"}
    rows = session.scalars(
        select(Grant).where(Grant.app_id == app_id, Grant.role.in_(user.role_list or [""]))
    ).all()
    return {g.permission for g in rows}


def has(perms: set[str], permission: str) -> bool:
    if "*" in perms or permission in perms:
        return True
    # 'admin' on an app implies everything within that app.
    if "admin" in perms:
        return True
    # 'edit' implies the ability to view.
    return permission == "view" and "edit" in perms


def visible_apps(session: Session, user: User) -> set[str] | None:
    """Returns the set of app ids the user can see, or None meaning 'all'."""
    if PLATFORM_ADMIN in user.role_list:
        return None
    rows = session.scalars(select(Grant).where(Grant.role.in_(user.role_list or [""]))).all()
    return {g.app_id for g in rows}
