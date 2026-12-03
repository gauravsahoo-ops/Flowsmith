"""Tenant management, isolation, and superadmin bootstrap tests."""

from __future__ import annotations

from types import SimpleNamespace

from tests.test_api.conftest import auth_headers, register


def _make_superadmin(user_id: int) -> None:
    from app.db import get_session
    from app.models import User

    db = get_session()
    try:
        user = db.get(User, user_id)
        user.role = "superadmin"
        db.commit()
    finally:
        db.close()


def _register_superadmin(client, email: str = "platform-owner@example.com") -> dict:
    data = register(client, email, "Password123!")
    _make_superadmin(data["user"]["id"])
    return data


def _create_tenant(
    client,
    headers: dict,
    *,
    name: str,
    admin_email: str,
    short_code: str,
) -> dict:
    resp = client.post(
        "/api/tenants",
        json={
            "name": name,
            "admin_email": admin_email,
            "admin_password": "TenantPass123!",
            "short_code": short_code,
        },
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["data"]


def test_superadmin_creates_tenant_and_admin_can_log_in(client):
    owner = _register_superadmin(client)
    tenant = _create_tenant(
        client,
        auth_headers(owner["token"]),
        name="Acme Robotics",
        admin_email="acme-admin@example.com",
        short_code="acme",
    )

    assert tenant["short_code"] == "acme"
    assert tenant["is_active"] is True
    assert tenant["admin_email"] == "acme-admin@example.com"
    assert tenant["user_count"] == 1

    login = client.post(
        "/api/auth/login",
        json={"email": "acme-admin@example.com", "password": "TenantPass123!"},
    )
    assert login.status_code == 200, login.text
    user = login.json()["data"]["user"]
    assert user["role"] == "admin"
    assert user["tenant"]["short_code"] == "acme"


def test_tenant_admin_manages_own_staff_only(client):
    owner = _register_superadmin(client)
    owner_headers = auth_headers(owner["token"])
    first = _create_tenant(
        client,
        owner_headers,
        name="First Tenant",
        admin_email="first-admin@example.com",
        short_code="first",
    )
    second = _create_tenant(
        client,
        owner_headers,
        name="Second Tenant",
        admin_email="second-admin@example.com",
        short_code="second",
    )

    first_login = client.post(
        "/api/auth/login",
        json={"email": "first-admin@example.com", "password": "TenantPass123!"},
    )
    second_login = client.post(
        "/api/auth/login",
        json={"email": "second-admin@example.com", "password": "TenantPass123!"},
    )
    first_headers = auth_headers(first_login.json()["data"]["token"])
    second_headers = auth_headers(second_login.json()["data"]["token"])

    staff = client.post(
        f"/api/tenants/{first['id']}/users",
        json={
            "email": "first-staff@example.com",
            "password": "StaffPass123!",
            "role": "staff",
        },
        headers=first_headers,
    )
    assert staff.status_code == 201, staff.text
    assert staff.json()["data"]["role"] == "staff"

    # A tenant admin cannot create another tenant admin or reach another tenant.
    promote = client.post(
        f"/api/tenants/{first['id']}/users",
        json={
            "email": "second-admin@example.com",
            "password": "OtherPass123!",
            "role": "admin",
        },
        headers=first_headers,
    )
    assert promote.status_code == 403
    cross = client.get(f"/api/tenants/{second['id']}", headers=first_headers)
    assert cross.status_code == 404

    # Staff cannot list tenants or manage accounts.
    staff_login = client.post(
        "/api/auth/login",
        json={"email": "first-staff@example.com", "password": "StaffPass123!"},
    )
    staff_headers = auth_headers(staff_login.json()["data"]["token"])
    assert client.get("/api/tenants", headers=staff_headers).status_code == 403
    assert client.get(f"/api/tenants/{first['id']}/users", headers=staff_headers).status_code == 403

    # The platform superadmin can create tenant admins in any tenant.
    admin = client.post(
        f"/api/tenants/{second['id']}/users",
        json={
            "email": "second-extra-admin@example.com",
            "password": "ExtraPass123!",
            "role": "admin",
        },
        headers=owner_headers,
    )
    assert admin.status_code == 201, admin.text
    assert admin.json()["data"]["role"] == "admin"


def test_tenant_suspension_blocks_login_and_existing_tokens(client):
    owner = _register_superadmin(client)
    owner_headers = auth_headers(owner["token"])
    tenant = _create_tenant(
        client,
        owner_headers,
        name="Suspended Tenant",
        admin_email="suspended-admin@example.com",
        short_code="suspended",
    )

    login = client.post(
        "/api/auth/login",
        json={"email": "suspended-admin@example.com", "password": "TenantPass123!"},
    )
    assert login.status_code == 200
    tenant_headers = auth_headers(login.json()["data"]["token"])
    assert client.get("/api/auth/me", headers=tenant_headers).status_code == 200

    suspended = client.patch(
        f"/api/tenants/{tenant['id']}",
        json={"is_active": False},
        headers=owner_headers,
    )
    assert suspended.status_code == 200, suspended.text

    blocked = client.post(
        "/api/auth/login",
        json={"email": "suspended-admin@example.com", "password": "TenantPass123!"},
    )
    assert blocked.status_code == 403
    assert client.get("/api/auth/me", headers=tenant_headers).status_code == 401
    assert client.get("/api/tenants/lookup/suspended").status_code == 404


def test_tenant_lookup_is_public_and_tenant_scoped(client):
    owner = _register_superadmin(client)
    _create_tenant(
        client,
        auth_headers(owner["token"]),
        name="Lookup Tenant",
        admin_email="lookup-admin@example.com",
        short_code="lookup",
    )

    lookup = client.get("/api/tenants/lookup/lookup")
    assert lookup.status_code == 200
    data = lookup.json()["data"]
    assert data["short_code"] == "lookup"
    assert data["branding"]["app_name"] == "Lookup Tenant"

    assert client.get("/api/tenants/lookup/unknown").status_code == 404


def test_tenant_workflows_are_isolated(client):
    owner = _register_superadmin(client)
    owner_headers = auth_headers(owner["token"])
    _create_tenant(
        client,
        owner_headers,
        name="Workflow Tenant A",
        admin_email="wf-a-admin@example.com",
        short_code="wf-a",
    )
    _create_tenant(
        client,
        owner_headers,
        name="Workflow Tenant B",
        admin_email="wf-b-admin@example.com",
        short_code="wf-b",
    )

    def _login(email: str) -> dict:
        resp = client.post(
            "/api/auth/login",
            json={"email": email, "password": "TenantPass123!"},
        )
        assert resp.status_code == 200, resp.text
        return auth_headers(resp.json()["data"]["token"])

    headers_a = _login("wf-a-admin@example.com")
    headers_b = _login("wf-b-admin@example.com")

    created = client.post(
        "/api/workflows",
        json={
            "name": "Tenant A Secret",
            "nodes": [{"id": "t", "type": "manual_trigger", "parameters": {}}],
            "connections": [],
        },
        headers=headers_a,
    )
    assert created.status_code == 201, created.text
    workflow_id = created.json()["data"]["id"]

    assert client.get(f"/api/workflows/{workflow_id}", headers=headers_b).status_code == 404
    listed_b = client.get("/api/workflows", headers=headers_b).json()["data"]
    assert workflow_id not in {item["id"] for item in listed_b}
    assert client.get(f"/api/workflows/{workflow_id}", headers=headers_a).status_code == 200


def test_ensure_superadmin_refuses_to_promote_unverified_account(client, monkeypatch):
    from app.db import get_session
    from app.models import User
    from app.services.tenants import ensure_superadmin

    register(client, "pre-registered@example.com", "Password123!")
    db = get_session()
    try:
        user = db.query(User).filter_by(email="pre-registered@example.com").one()
        assert user.role != "superadmin"

        monkeypatch.setattr(
            "app.services.tenants.get_settings",
            lambda: SimpleNamespace(
                superadmin_email="pre-registered@example.com",
                superadmin_password="DifferentSecret123!",
            ),
        )
        assert ensure_superadmin(db) is None
        db.refresh(user)
        assert user.role != "superadmin"

        monkeypatch.setattr(
            "app.services.tenants.get_settings",
            lambda: SimpleNamespace(
                superadmin_email="pre-registered@example.com",
                superadmin_password="Password123!",
            ),
        )
        seeded = ensure_superadmin(db)
        assert seeded is not None
        assert seeded.id == user.id
        db.refresh(user)
        assert user.role == "superadmin"
    finally:
        db.close()
