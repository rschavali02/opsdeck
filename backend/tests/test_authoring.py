"""Authoring an app without writing code: infer a schema, create the app,
load data, and connect it to an existing service — all under the same RBAC and
audit rules the seeded apps obey."""

from __future__ import annotations

import os
import tempfile

import pytest

DB_FILE = os.path.join(tempfile.mkdtemp(), "authoring.db")
os.environ["OPSDECK_DB"] = DB_FILE

from fastapi.testclient import TestClient  # noqa: E402

from app.builder import infer_schema, parse_sample  # noqa: E402
from app.connectors import set_http_client  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402

VENDOR_CSV = """vendor_id,vendor_name,tax_id,spend_usd,tier,onboarded_on,status
V-1,Northwind Ltd,84-1122334,120000,strategic,2026-01-14,active
V-2,Acme Freight,84-9988776,4200.50,standard,2026-03-02,active
V-3,Globex Cloud,84-5566778,88000,strategic,2026-02-19,under_review
V-4,Initech Legal,84-1029384,15000,standard,2026-04-08,active
"""


@pytest.fixture(scope="module", autouse=True)
def seeded() -> None:
    seed(reset=True)
    set_http_client(TestClient(app))
    yield
    set_http_client(None)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def as_user(email: str) -> dict[str, str]:
    return {"X-Opsdeck-User": email}


def test_sample_parsing_types_columns_and_flags_pii() -> None:
    schema = infer_schema(parse_sample(VENDOR_CSV))
    fields = {f["name"]: f for f in schema["fields"]}
    assert fields["spend_usd"]["type"] == "money"
    assert fields["onboarded_on"]["type"] == "date"
    assert fields["tier"]["type"] == "enum"
    assert fields["tier"]["options"] == ["standard", "strategic"]
    assert fields["tax_id"]["sensitive"] is True
    assert fields["vendor_name"]["sensitive"] is False
    assert schema["id_field"] == "vendor_id"
    # Four-eyes needs an actor column, and it is not the author's job to know that.
    assert "last_actor_email" in fields
    assert [f["field"] for f in schema["filters"]] == ["tier", "status"]


def test_ops_manager_authors_an_app_from_pasted_data(client: TestClient) -> None:
    headers = as_user("priya@example.com")
    schema = client.post(
        "/api/admin/schema/infer", headers=headers, json={"sample_text": VENDOR_CSV}
    ).json()

    spec = {
        "app_id": "vendor_reviews",
        "name": "Vendor Reviews",
        "description": "Annual vendor risk review queue.",
        "owner_role": "ops_manager",
        "datasource": {"kind": "internal", "id_field": schema["id_field"]},
        "fields": schema["fields"],
        "list_columns": schema["list_columns"],
        "filters": schema["filters"],
        "actions": [
            {
                "id": "approve",
                "label": "Approve",
                "sets": {"status": "active"},
                "requires_reason": True,
                "four_eyes": True,
            }
        ],
    }
    created = client.post(
        "/api/admin/apps",
        headers=headers,
        json={"spec": spec, "rows": parse_sample(VENDOR_CSV)},
    )
    assert created.status_code == 200, created.text
    assert created.json()["rows_imported"] == 4

    # New apps land in dev only; prod stays untouched until an explicit promote.
    assert client.get("/api/apps/vendor_reviews?env=prod", headers=headers).status_code == 404
    dev = client.get("/api/apps/vendor_reviews?env=dev", headers=headers).json()
    assert dev["spec"]["name"] == "Vendor Reviews"

    rows = client.get("/api/apps/vendor_reviews/records?env=dev", headers=headers).json()
    assert rows["count"] == 4

    client.post("/api/admin/apps/vendor_reviews/promote", headers=headers)
    assert "vendor_reviews" in {
        a["app_id"] for a in client.get("/api/apps", headers=headers).json()
    }


def test_draft_merges_a_template_with_the_authors_data(client: TestClient) -> None:
    drafted = client.post(
        "/api/admin/apps/draft",
        headers=as_user("priya@example.com"),
        json={
            "name": "Chargeback queue",
            "owner_role": "ops_manager",
            "template_id": "approval_queue",
            "sample_text": VENDOR_CSV,
        },
    ).json()
    spec = drafted["spec"]
    assert spec["app_id"] == "chargeback_queue"
    # The template's governance survives; the author's columns are added to it.
    assert [a["id"] for a in spec["actions"]] == ["request_info", "approve", "reject"]
    assert next(a for a in spec["actions"] if a["id"] == "approve")["four_eyes"] is True
    names = {f["name"] for f in spec["fields"]}
    assert {"subject", "status"} <= names and {"vendor_name", "tax_id"} <= names
    assert spec["datasource"]["id_field"] == "vendor_id"
    # A draft is edited as a whole document, so no optional key may be missing.
    for action in spec["actions"]:
        assert {"sets", "when", "style", "requires_reason", "four_eyes"} <= action.keys()
    for field in spec["fields"]:
        assert {"options", "required", "readonly", "sensitive"} <= field.keys()


def test_authored_app_inherits_rbac_and_redaction(client: TestClient) -> None:
    # Nobody outside the owner role was granted anything at creation time.
    support = client.get("/api/apps/vendor_reviews?env=dev", headers=as_user("sam@example.com"))
    assert support.status_code == 403

    client.post(
        "/api/admin/grants",
        headers=as_user("priya@example.com"),
        json={"role": "support", "app_id": "vendor_reviews", "permission": "view"},
    )
    record = client.get(
        "/api/apps/vendor_reviews/records/V-1?env=dev", headers=as_user("sam@example.com")
    ).json()
    assert record["record"]["tax_id"] == "[redacted]"


def test_creating_an_app_requires_the_capability_and_denials_are_audited(
    client: TestClient,
) -> None:
    denied = client.post(
        "/api/admin/apps",
        headers=as_user("sam@example.com"),
        json={
            "spec": {
                "app_id": "shadow_it",
                "name": "Shadow IT",
                "fields": [{"name": "id", "label": "ID"}],
            }
        },
    )
    assert denied.status_code == 403

    events = client.get(
        "/api/audit?app_id=platform", headers=as_user("amara@example.com")
    ).json()["items"]
    assert events[0]["action"] == "platform.create_app"
    assert events[0]["outcome"] == "denied"
    assert events[0]["actor"] == "sam@example.com"


def test_duplicate_app_ids_and_broken_references_are_refused(client: TestClient) -> None:
    headers = as_user("priya@example.com")
    spec = client.get("/api/apps/vendor_reviews?env=dev", headers=headers).json()["spec"]
    assert client.post("/api/admin/apps", headers=headers, json={"spec": spec}).status_code == 409

    spec["app_id"] = "vendor_reviews_2"
    spec["actions"] = [{"id": "approve", "label": "Approve", "sets": {"nope": "x"}}]
    broken = client.post("/api/admin/apps", headers=headers, json={"spec": spec})
    assert broken.status_code == 422
    assert "unknown fields" in broken.json()["detail"]


def test_records_can_be_created_and_imported_after_the_fact(client: TestClient) -> None:
    headers = as_user("priya@example.com")
    created = client.post(
        "/api/apps/vendor_reviews/records?env=dev",
        headers=headers,
        json={
            "values": {"vendor_id": "V-9", "vendor_name": "Umbrella Ops", "tier": "standard"},
            "reason": "new vendor onboarding",
        },
    )
    assert created.status_code == 200
    assert created.json()["record"]["last_actor_email"] == "priya@example.com"

    imported = client.post(
        "/api/admin/apps/vendor_reviews/import?env=dev",
        headers=headers,
        json={"rows": [], "sample_text": "vendor_id,vendor_name,tier\nV-10,Soylent Foods,standard"},
    )
    assert imported.json()["imported"] == 1

    events = client.get(
        "/api/audit?app_id=vendor_reviews&env=dev", headers=as_user("amara@example.com")
    ).json()["items"]
    assert {"record.create", "record.import"} <= {e["action"] for e in events}


def test_connections_are_engineering_gated_and_reusable(client: TestClient) -> None:
    ops = as_user("priya@example.com")
    engineer = as_user("dev@example.com")

    assert (
        client.post(
            "/api/connections",
            headers=ops,
            json={"name": "Ledger", "base_url": "http://127.0.0.1:8000/demo"},
        ).status_code
        == 403
    )

    created = client.post(
        "/api/connections",
        headers=engineer,
        json={
            "name": "Flag service (staging)",
            "base_url": "http://127.0.0.1:8000/demo/flag-service",
            "auth_env": "FLAG_SERVICE_TOKEN",
        },
    )
    assert created.status_code == 200
    connection_id = created.json()["id"]

    probe = client.post(
        f"/api/connections/{connection_id}/test", headers=engineer, json={"resource": "flags"}
    ).json()
    assert probe["ok"] is True
    assert probe["rows"] >= 4

    schema = client.post(
        "/api/admin/schema/infer",
        headers=engineer,
        json={"connection_id": connection_id, "resource": "flags"},
    ).json()
    assert {f["name"] for f in schema["fields"]} >= {"key", "enabled", "rollout_pct"}

    spec = {
        "app_id": "staging_flags",
        "name": "Staging Flags",
        "owner_role": "platform_eng",
        "datasource": {
            "kind": "rest",
            "connection_id": connection_id,
            "resource": "flags",
            "id_field": "key",
        },
        "fields": schema["fields"],
        "list_columns": schema["list_columns"],
        "actions": [{"id": "disable", "label": "Disable", "sets": {"enabled": False}}],
    }
    assert (
        client.post("/api/admin/apps", headers=engineer, json={"spec": spec}).status_code == 200
    )

    rows = client.get("/api/apps/staging_flags/records?env=dev", headers=engineer).json()
    assert rows["count"] >= 4

    # The connection is now load-bearing for an app, so it cannot be deleted.
    assert client.delete(f"/api/connections/{connection_id}", headers=engineer).status_code == 409


def test_connections_never_expose_credential_values(client: TestClient) -> None:
    os.environ["FLAG_SERVICE_TOKEN"] = "super-secret"
    try:
        items = client.get("/api/connections", headers=as_user("dev@example.com")).json()["items"]
    finally:
        del os.environ["FLAG_SERVICE_TOKEN"]
    seeded_connection = next(c for c in items if c["id"] == "flag_service")
    assert seeded_connection["auth_env"] == "FLAG_SERVICE_TOKEN"
    assert seeded_connection["credential_present"] is True
    assert "super-secret" not in str(items)
    assert seeded_connection["used_by"] == ["feature_flags"]
