"""Seeds the demo tenant: three apps, their specs, sample rows, users, grants.

Run with ``python -m app.seed`` (add ``--reset`` to start from an empty DB).
The three apps mirror the ones the customer runs on Power Apps today: a KYC
review queue, a refunds dashboard, and a feature-flag admin panel that fronts an
existing service over HTTP rather than copying its data.
"""

from __future__ import annotations

import argparse
import datetime as dt
from typing import Any

from sqlalchemy import delete, select

from .db import SessionLocal, engine, init_db
from .models import AppSpec, AuditEvent, Base, Connection, Grant, Record, User
from .spec import validate_spec

KYC_SPEC: dict[str, Any] = {
    "app_id": "kyc_review",
    "name": "KYC Review Queue",
    "description": "Manual review of applicants flagged by the automated screening rules.",
    "icon": "shield",
    "owner_role": "ops_manager",
    "datasource": {"kind": "internal"},
    "fields": [
        {"name": "id", "label": "Case", "type": "string", "readonly": True},
        {"name": "applicant_name", "label": "Applicant", "type": "string", "required": True},
        {
            "name": "entity_type",
            "label": "Entity type",
            "type": "enum",
            "options": ["individual", "sole_prop", "llc", "corp"],
        },
        {"name": "country", "label": "Country", "type": "string"},
        {"name": "tax_id", "label": "Tax ID", "type": "string", "sensitive": True},
        {"name": "dob", "label": "Date of birth", "type": "date", "sensitive": True},
        {"name": "risk_score", "label": "Risk score", "type": "number", "readonly": True},
        {
            "name": "flag_reason",
            "label": "Screening flag",
            "type": "string",
            "readonly": True,
        },
        {
            "name": "status",
            "label": "Status",
            "type": "enum",
            "options": ["pending", "needs_info", "approved", "rejected"],
            "readonly": True,
        },
        {"name": "assigned_to", "label": "Assigned to", "type": "string"},
        {"name": "notes", "label": "Reviewer notes", "type": "text"},
        {"name": "submitted_at", "label": "Submitted", "type": "date", "readonly": True},
        {
            "name": "last_actor_email",
            "label": "Last actor",
            "type": "string",
            "readonly": True,
        },
    ],
    "list_columns": ["id", "applicant_name", "entity_type", "risk_score", "flag_reason", "status"],
    "filters": [
        {"field": "status", "label": "Status", "kind": "select"},
        {"field": "entity_type", "label": "Entity type", "kind": "select"},
    ],
    "default_sort": "-risk_score",
    "actions": [
        {
            "id": "request_info",
            "label": "Request more info",
            "sets": {"status": "needs_info"},
            "when": {"status": "pending"},
            "requires_reason": True,
        },
        {
            "id": "approve",
            "label": "Approve",
            "style": "primary",
            "sets": {"status": "approved"},
            "requires_reason": True,
            "four_eyes": True,
        },
        {
            "id": "reject",
            "label": "Reject",
            "style": "danger",
            "sets": {"status": "rejected"},
            "requires_reason": True,
        },
    ],
}

REFUNDS_SPEC: dict[str, Any] = {
    "app_id": "refunds",
    "name": "Refunds Dashboard",
    "description": "Review, approve, and settle customer refund requests.",
    "icon": "receipt",
    "owner_role": "ops_manager",
    "datasource": {"kind": "internal"},
    "fields": [
        {"name": "id", "label": "Refund", "type": "string", "readonly": True},
        {"name": "customer_email", "label": "Customer", "type": "string"},
        {"name": "amount_usd", "label": "Amount", "type": "money", "readonly": True},
        {"name": "card_last4", "label": "Card", "type": "string", "sensitive": True},
        {
            "name": "reason_code",
            "label": "Reason",
            "type": "enum",
            "options": ["duplicate", "fraud", "service_issue", "goodwill"],
        },
        {
            "name": "status",
            "label": "Status",
            "type": "enum",
            "options": ["requested", "approved", "denied", "paid"],
            "readonly": True,
        },
        {"name": "requested_by", "label": "Requested by", "type": "string", "readonly": True},
        {"name": "created_at", "label": "Created", "type": "date", "readonly": True},
        {"name": "notes", "label": "Notes", "type": "text"},
        {
            "name": "last_actor_email",
            "label": "Last actor",
            "type": "string",
            "readonly": True,
        },
    ],
    "list_columns": ["id", "customer_email", "amount_usd", "reason_code", "status", "created_at"],
    "filters": [
        {"field": "status", "label": "Status", "kind": "select"},
        {"field": "reason_code", "label": "Reason", "kind": "select"},
        {"field": "customer_email", "label": "Customer", "kind": "search"},
    ],
    "default_sort": "-amount_usd",
    "actions": [
        {
            "id": "approve",
            "label": "Approve refund",
            "style": "primary",
            "sets": {"status": "approved"},
            "when": {"status": "requested"},
            "requires_reason": True,
            "four_eyes": True,
        },
        {
            "id": "deny",
            "label": "Deny",
            "style": "danger",
            "sets": {"status": "denied"},
            "when": {"status": "requested"},
            "requires_reason": True,
        },
        {
            "id": "mark_paid",
            "label": "Mark as paid",
            "sets": {"status": "paid"},
            "when": {"status": "approved"},
        },
    ],
}

FLAGS_SPEC: dict[str, Any] = {
    "app_id": "feature_flags",
    "name": "Feature Flag Admin",
    "description": "Front-end over the existing flag service; no data is copied.",
    "icon": "toggle",
    "owner_role": "platform_eng",
    # Reads through a registered connection: the host and credential live on
    # the connection, so re-pointing the service touches no app spec.
    "datasource": {
        "kind": "rest",
        "connection_id": "flag_service",
        "resource": "flags",
        "id_field": "key",
    },
    "fields": [
        {"name": "key", "label": "Flag", "type": "string", "readonly": True},
        {"name": "enabled", "label": "Enabled", "type": "bool", "readonly": True},
        {"name": "rollout_pct", "label": "Rollout %", "type": "number", "readonly": True},
        {"name": "owner", "label": "Owner", "type": "string"},
        {"name": "environment", "label": "Environment", "type": "string", "readonly": True},
        {
            "name": "last_actor_email",
            "label": "Last actor",
            "type": "string",
            "readonly": True,
        },
    ],
    "list_columns": ["key", "enabled", "rollout_pct", "owner", "environment"],
    "filters": [{"field": "key", "label": "Flag", "kind": "search"}],
    "default_sort": "key",
    "actions": [
        {
            "id": "enable",
            "label": "Enable",
            "style": "primary",
            "sets": {"enabled": True},
            "when": {"enabled": False},
        },
        {
            "id": "disable",
            "label": "Disable",
            "style": "danger",
            "sets": {"enabled": False, "rollout_pct": 0},
            "when": {"enabled": True},
            "requires_reason": True,
        },
        {
            "id": "full_rollout",
            "label": "Ramp to 100%",
            "sets": {"rollout_pct": 100, "enabled": True},
            "requires_reason": True,
        },
    ],
}

CONNECTIONS = [
    (
        "flag_service",
        "Flag service",
        "http://127.0.0.1:8000/demo/flag-service",
        "FLAG_SERVICE_TOKEN",
        "Existing internal service. Apps read and write it; nothing is copied.",
    ),
]

USERS = [
    ("u_amara", "amara@example.com", "Amara Okafor", "platform_admin"),
    ("u_priya", "priya@example.com", "Priya Nair", "ops_manager"),
    ("u_jordan", "jordan@example.com", "Jordan Blake", "ops_analyst"),
    ("u_sam", "sam@example.com", "Sam Rivera", "support"),
    ("u_dev", "dev@example.com", "Dev Mehta", "platform_eng"),
]

GRANTS = [
    # Platform capabilities: who may author apps, and who may register data
    # connections. Ops manages its own apps; connectivity stays with platform
    # engineering, because a connection is a credential decision.
    ("ops_manager", "platform", "create_app"),
    ("platform_eng", "platform", "create_app"),
    ("platform_eng", "platform", "manage_connections"),
    ("ops_analyst", "kyc_review", "view"),
    ("ops_analyst", "kyc_review", "act:request_info"),
    ("ops_manager", "kyc_review", "view"),
    ("ops_manager", "kyc_review", "view_sensitive"),
    ("ops_manager", "kyc_review", "edit"),
    ("ops_manager", "kyc_review", "act:approve"),
    ("ops_manager", "kyc_review", "act:reject"),
    ("ops_manager", "kyc_review", "admin"),
    ("support", "refunds", "view"),
    ("ops_analyst", "refunds", "view"),
    ("ops_analyst", "refunds", "act:deny"),
    ("ops_manager", "refunds", "view"),
    ("ops_manager", "refunds", "view_sensitive"),
    ("ops_manager", "refunds", "edit"),
    ("ops_manager", "refunds", "act:approve"),
    ("ops_manager", "refunds", "act:deny"),
    ("ops_manager", "refunds", "act:mark_paid"),
    ("ops_manager", "refunds", "admin"),
    ("platform_eng", "feature_flags", "view"),
    ("platform_eng", "feature_flags", "edit"),
    ("platform_eng", "feature_flags", "act:enable"),
    ("platform_eng", "feature_flags", "act:disable"),
    ("platform_eng", "feature_flags", "act:full_rollout"),
    ("platform_eng", "feature_flags", "admin"),
    ("ops_manager", "feature_flags", "view"),
]

KYC_ROWS = [
    (
        "KYC-1041",
        "Marisol Vega",
        "individual",
        "US",
        "***-**-4412",
        "1989-03-14",
        88,
        "PEP name match",
        "pending",
        "jordan@example.com",
    ),
    (
        "KYC-1042",
        "Northwind Freight LLC",
        "llc",
        "US",
        "82-4419006",
        "",
        74,
        "Beneficial owner mismatch",
        "pending",
        "jordan@example.com",
    ),
    (
        "KYC-1043",
        "Tobias Lund",
        "individual",
        "SE",
        "***-**-9921",
        "1994-11-02",
        61,
        "Address unverifiable",
        "needs_info",
        "jordan@example.com",
    ),
    (
        "KYC-1044",
        "Aster Coffee Co",
        "sole_prop",
        "US",
        "45-2210871",
        "",
        92,
        "Sanctions fuzzy match",
        "pending",
        "",
    ),
    (
        "KYC-1045",
        "Helios Trading Corp",
        "corp",
        "SG",
        "53-9911223",
        "",
        55,
        "High-risk industry",
        "pending",
        "priya@example.com",
    ),
    (
        "KYC-1046",
        "Dana Whitfield",
        "individual",
        "US",
        "***-**-1180",
        "1976-07-30",
        34,
        "Document quality",
        "approved",
        "priya@example.com",
    ),
    (
        "KYC-1047",
        "Kestrel Logistics",
        "llc",
        "MX",
        "91-7745120",
        "",
        79,
        "Cross-border volume",
        "pending",
        "",
    ),
    (
        "KYC-1048",
        "Owen Baptiste",
        "individual",
        "CA",
        "***-**-6654",
        "1990-01-19",
        44,
        "Device reputation",
        "rejected",
        "priya@example.com",
    ),
]

REFUND_ROWS = [
    (
        "RF-8801",
        "lena@customer.com",
        1240.00,
        "4412",
        "service_issue",
        "requested",
        "sam@example.com",
        "2026-08-24",
    ),
    (
        "RF-8802",
        "marcus@customer.com",
        89.99,
        "9017",
        "duplicate",
        "requested",
        "sam@example.com",
        "2026-08-24",
    ),
    (
        "RF-8803",
        "aya@customer.com",
        4300.00,
        "2231",
        "fraud",
        "requested",
        "jordan@example.com",
        "2026-08-25",
    ),
    (
        "RF-8804",
        "peter@customer.com",
        25.00,
        "7788",
        "goodwill",
        "approved",
        "sam@example.com",
        "2026-08-22",
    ),
    (
        "RF-8805",
        "sofia@customer.com",
        610.50,
        "3390",
        "service_issue",
        "paid",
        "sam@example.com",
        "2026-08-19",
    ),
    (
        "RF-8806",
        "raj@customer.com",
        178.25,
        "1145",
        "duplicate",
        "denied",
        "jordan@example.com",
        "2026-08-21",
    ),
    (
        "RF-8807",
        "nina@customer.com",
        2050.00,
        "6672",
        "fraud",
        "requested",
        "sam@example.com",
        "2026-08-26",
    ),
    (
        "RF-8808",
        "will@customer.com",
        45.00,
        "8123",
        "goodwill",
        "requested",
        "sam@example.com",
        "2026-08-26",
    ),
]


def publish(session, spec: dict[str, Any]) -> None:
    parsed = validate_spec(spec)
    for env in ("dev", "prod"):
        session.add(
            AppSpec(
                app_id=parsed.app_id,
                env=env,
                version=1,
                spec=parsed.model_dump(),
                edited_by="seed",
                note="initial seed",
            )
        )


def seed(reset: bool = False) -> None:
    if reset:
        Base.metadata.drop_all(engine)
    init_db()
    session = SessionLocal()
    try:
        if session.scalars(select(AppSpec).limit(1)).first() and not reset:
            print("database already seeded; pass --reset to rebuild")
            return
        for table in (AppSpec, Record, Grant, User, AuditEvent, Connection):
            session.execute(delete(table))

        for cid, cname, base_url, auth_env, note in CONNECTIONS:
            session.add(
                Connection(
                    id=cid,
                    name=cname,
                    kind="rest",
                    base_url=base_url,
                    auth_env=auth_env,
                    note=note,
                    created_by="seed",
                )
            )
        for uid, email, name, roles in USERS:
            session.add(User(id=uid, email=email, name=name, roles=roles))
        for role, app_id, permission in GRANTS:
            session.add(Grant(role=role, app_id=app_id, permission=permission))
        for spec in (KYC_SPEC, REFUNDS_SPEC, FLAGS_SPEC):
            publish(session, spec)

        base = dt.date(2026, 8, 20)
        for i, row in enumerate(KYC_ROWS):
            (rid, name, entity, country, tax_id, dob, score, flag, status, assigned) = row
            data = {
                "applicant_name": name,
                "entity_type": entity,
                "country": country,
                "tax_id": tax_id,
                "dob": dob,
                "risk_score": score,
                "flag_reason": flag,
                "status": status,
                "assigned_to": assigned,
                "notes": "",
                "submitted_at": (base + dt.timedelta(days=i % 7)).isoformat(),
                "last_actor_email": "",
            }
            for env in ("dev", "prod"):
                session.add(Record(app_id="kyc_review", env=env, record_id=rid, data=dict(data)))

        for rid, email, amount, card, reason, status, requester, created in REFUND_ROWS:
            data = {
                "customer_email": email,
                "amount_usd": amount,
                "card_last4": card,
                "reason_code": reason,
                "status": status,
                "requested_by": requester,
                "created_at": created,
                "notes": "",
                "last_actor_email": "",
            }
            for env in ("dev", "prod"):
                session.add(Record(app_id="refunds", env=env, record_id=rid, data=dict(data)))

        session.commit()
        print(f"seeded 3 apps, {len(USERS)} users, {len(GRANTS)} grants")
    finally:
        session.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    seed(reset=args.reset)
