from __future__ import annotations

import os
import tempfile

import pytest

DB_FILE = os.path.join(tempfile.mkdtemp(), "test.db")
os.environ["OPSDECK_DB"] = DB_FILE

from fastapi.testclient import TestClient  # noqa: E402

from app.connectors import set_http_client  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def seeded() -> None:
    seed(reset=True)
    # Point the 'rest' connector at the in-process app instead of a live port.
    set_http_client(TestClient(app))
    yield
    set_http_client(None)


@pytest.fixture()
def client() -> TestClient:
    return TestClient(app)


def as_user(client: TestClient, email: str) -> dict[str, str]:
    return {"X-Opsdeck-User": email}


def test_rbac_hides_apps_the_role_cannot_see(client: TestClient) -> None:
    support = client.get("/api/apps", headers=as_user(client, "sam@example.com")).json()
    assert [a["app_id"] for a in support] == ["refunds"]

    admin = client.get("/api/apps", headers=as_user(client, "amara@example.com")).json()
    assert {a["app_id"] for a in admin} == {"kyc_review", "refunds", "feature_flags"}


def test_sensitive_fields_are_redacted_without_grant(client: TestClient) -> None:
    analyst = client.get(
        "/api/apps/kyc_review/records/KYC-1041", headers=as_user(client, "jordan@example.com")
    ).json()
    assert analyst["record"]["tax_id"] == "[redacted]"

    manager = client.get(
        "/api/apps/kyc_review/records/KYC-1041", headers=as_user(client, "priya@example.com")
    ).json()
    assert manager["record"]["tax_id"] == "***-**-4412"


def test_default_sort_orders_numbers_numerically(client: TestClient) -> None:
    rows = client.get(
        "/api/apps/refunds/records", headers=as_user(client, "priya@example.com")
    ).json()["items"]
    amounts = [float(r["amount_usd"]) for r in rows]
    assert amounts == sorted(amounts, reverse=True)


def test_action_requires_permission_and_is_audited(client: TestClient) -> None:
    denied = client.post(
        "/api/apps/kyc_review/records/KYC-1042/actions/approve",
        headers=as_user(client, "jordan@example.com"),
        json={"reason": "looks fine"},
    )
    assert denied.status_code == 403

    events = client.get(
        "/api/audit?app_id=kyc_review&record_id=KYC-1042",
        headers=as_user(client, "amara@example.com"),
    ).json()["items"]
    assert events[0]["outcome"] == "denied"
    assert events[0]["actor"] == "jordan@example.com"


def test_action_requires_reason(client: TestClient) -> None:
    response = client.post(
        "/api/apps/kyc_review/records/KYC-1042/actions/approve",
        headers=as_user(client, "priya@example.com"),
        json={"reason": "  "},
    )
    assert response.status_code == 400


def test_four_eyes_blocks_the_same_actor_twice(client: TestClient) -> None:
    headers = as_user(client, "priya@example.com")
    first = client.post(
        "/api/apps/refunds/records/RF-8807/actions/deny",
        headers=headers,
        json={"reason": "chargeback already filed"},
    )
    assert first.status_code == 200

    second = client.post(
        "/api/apps/refunds/records/RF-8801/actions/approve",
        headers=headers,
        json={"reason": "valid service outage"},
    )
    assert second.status_code == 200

    # Priya is now the last actor on RF-8801, so a second approval by her is refused.
    detail = client.get("/api/apps/refunds/records/RF-8801", headers=headers).json()
    approve = next(a for a in detail["actions"] if a["id"] == "approve")
    assert approve["enabled"] is False


def test_state_machine_blocks_out_of_order_transitions(client: TestClient) -> None:
    response = client.post(
        "/api/apps/refunds/records/RF-8805/actions/approve",
        headers=as_user(client, "priya@example.com"),
        json={"reason": "already paid"},
    )
    assert response.status_code == 409


def test_audit_chain_verifies(client: TestClient) -> None:
    result = client.get("/api/audit/verify", headers=as_user(client, "amara@example.com")).json()
    assert result["valid"] is True
    assert result["checked"] > 0


def test_spec_edit_lands_in_dev_only_until_promoted(client: TestClient) -> None:
    headers = as_user(client, "priya@example.com")
    spec = client.get("/api/apps/kyc_review?env=dev", headers=headers).json()["spec"]
    spec["name"] = "KYC Review Queue (EU)"

    saved = client.put(
        "/api/admin/apps/kyc_review/spec",
        headers=headers,
        json={"spec": spec, "note": "rename for EU rollout"},
    )
    assert saved.status_code == 200

    prod = client.get("/api/apps/kyc_review?env=prod", headers=headers).json()
    assert prod["spec"]["name"] == "KYC Review Queue"

    dev = client.get("/api/apps/kyc_review?env=dev", headers=headers).json()
    assert dev["spec"]["name"] == "KYC Review Queue (EU)"

    client.post("/api/admin/apps/kyc_review/promote", headers=headers)
    promoted = client.get("/api/apps/kyc_review?env=prod", headers=headers).json()
    assert promoted["spec"]["name"] == "KYC Review Queue (EU)"


def test_invalid_spec_is_rejected(client: TestClient) -> None:
    headers = as_user(client, "priya@example.com")
    spec = client.get("/api/apps/refunds?env=dev", headers=headers).json()["spec"]
    spec["list_columns"] = ["does_not_exist"]
    response = client.put(
        "/api/admin/apps/refunds/spec", headers=headers, json={"spec": spec, "note": "typo"}
    )
    assert response.status_code == 422


def test_rest_connector_reads_through_to_the_upstream_service(client: TestClient) -> None:
    headers = as_user(client, "dev@example.com")
    rows = client.get("/api/apps/feature_flags/records", headers=headers).json()
    assert {r["id"] for r in rows["items"]} >= {"instant_payouts", "new_kyc_vendor"}

    response = client.post(
        "/api/apps/feature_flags/records/instant_payouts/actions/disable",
        headers=headers,
        json={"reason": "elevated payout failures"},
    )
    assert response.status_code == 200
    assert response.json()["record"]["enabled"] is False

    upstream = client.get("/demo/flag-service/flags/instant_payouts").json()
    assert upstream["enabled"] is False
    assert upstream["last_actor_email"] == "dev@example.com"
