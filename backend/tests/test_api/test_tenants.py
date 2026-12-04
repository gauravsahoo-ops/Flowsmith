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


def test_superadmin_edits_tenant_admin_details(client):
    owner = _register_superadmin(client, email="edit-owner@example.com")
    owner_headers = auth_headers(owner["token"])
    tenant = _create_tenant(
        client,
        owner_headers,
        name="Editable Tenant",
        admin_email="editable-admin@example.com",
        short_code="editable",
    )

    edited = client.patch(
        f"/api/tenants/{tenant['id']}",
        json={
            "name": "Editable Tenant Renamed",
            "description": "Updated by the platform owner",
            "admin_email": "renamed-admin@example.com",
            "admin_password": "RenamedPass123!",
            "require_mfa": False,
        },
        headers=owner_headers,
    )
    assert edited.status_code == 200, edited.text
    body = edited.json()["data"]
    assert body["name"] == "Editable Tenant Renamed"
    assert body["admin_email"] == "renamed-admin@example.com"
    assert body["require_mfa"] is False

    old_login = client.post(
        "/api/auth/login",
        json={"email": "editable-admin@example.com", "password": "TenantPass123!"},
    )
    assert old_login.status_code == 401
    new_login = client.post(
        "/api/auth/login",
        json={"email": "renamed-admin@example.com", "password": "RenamedPass123!"},
    )
    assert new_login.status_code == 200, new_login.text

    admin_headers = auth_headers(new_login.json()["data"]["token"])
    forbidden = client.patch(
        f"/api/tenants/{tenant['id']}",
        json={"admin_email": "not-allowed@example.com"},
        headers=admin_headers,
    )
    assert forbidden.status_code == 403


def test_superadmin_purges_tenant_and_all_tenant_data(client):
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.db import get_session
    from app.models import (
        Credential,
        DataTable,
        Execution,
        ExecutionStep,
        Organization,
        User,
        WorkflowRecord,
        Workspace,
    )

    owner = _register_superadmin(client, email="purge-owner@example.com")
    owner_headers = auth_headers(owner["token"])
    tenant = _create_tenant(
        client,
        owner_headers,
        name="Disposable Tenant",
        admin_email="disposable-admin@example.com",
        short_code="disposable",
    )
    keeper = _create_tenant(
        client,
        owner_headers,
        name="Keeper Tenant",
        admin_email="keeper-admin@example.com",
        short_code="keeper",
    )

    login = client.post(
        "/api/auth/login",
        json={"email": "disposable-admin@example.com", "password": "TenantPass123!"},
    )
    assert login.status_code == 200, login.text
    tenant_headers = auth_headers(login.json()["data"]["token"])
    workflow = client.post(
        "/api/workflows",
        json={
            "name": "Disposable Workflow",
            "nodes": [{"id": "trigger", "type": "manual_trigger", "parameters": {}}],
            "connections": [],
        },
        headers=tenant_headers,
    )
    assert workflow.status_code == 201, workflow.text
    workflow_id = workflow.json()["data"]["id"]

    execution_id = "exec_purge_disposable"
    with get_session() as db:
        db.add(Execution(
            id=execution_id,
            workflow_id=workflow_id,
            user_id=tenant["admin_user_id"],
            workflow_version=1,
            workflow_data={"id": workflow_id, "nodes": [], "connections": []},
            trigger="manual",
            status="success",
            organization_id=tenant["id"],
            workspace_id=tenant["workspace_id"],
        ))
        db.flush()
        db.add(ExecutionStep(
            id="step_purge_disposable",
            execution_id=execution_id,
            node_id="trigger",
            node_type="manual_trigger",
            sequence_number=1,
            status="success",
            started_at=datetime.now(UTC),
        ))
        db.add(Credential(
            id="cred_purge_disposable",
            user_id=tenant["admin_user_id"],
            name="Disposable Credential",
            type="http",
            data=b"{}",
        ))
        db.add(DataTable(
            id="dt_purge_disposable",
            name="Disposable Table",
            workspace_id=tenant["workspace_id"],
            user_id=tenant["admin_user_id"],
        ))
        db.commit()

    mismatch = client.post(
        f"/api/tenants/{tenant['id']}/purge",
        json={"confirm": "wrong-code"},
        headers=owner_headers,
    )
    assert mismatch.status_code == 422
    assert client.get(f"/api/workflows/{workflow_id}", headers=tenant_headers).status_code == 200

    purged = client.post(
        f"/api/tenants/{tenant['id']}/purge",
        json={"confirm": "disposable"},
        headers=owner_headers,
    )
    assert purged.status_code == 200, purged.text
    result = purged.json()["data"]
    assert result["deleted"] is True
    assert result["workflows"] >= 1
    assert result["executions"] >= 1

    with get_session() as db:
        assert db.get(Organization, tenant["id"]) is None
        assert db.get(User, tenant["admin_user_id"]) is None
        assert db.get(Workspace, tenant["workspace_id"]) is None
        assert db.get(WorkflowRecord, workflow_id) is None
        assert db.get(Execution, execution_id) is None
        assert db.get(Credential, "cred_purge_disposable") is None
        assert db.get(DataTable, "dt_purge_disposable") is None
        assert db.scalar(
            select(Organization).where(Organization.id == keeper["id"])
        ) is not None

    assert client.post(
        "/api/auth/login",
        json={"email": "disposable-admin@example.com", "password": "TenantPass123!"},
    ).status_code == 401
    listed = client.get("/api/tenants", headers=owner_headers).json()["data"]
    assert tenant["id"] not in {item["id"] for item in listed}
    assert keeper["id"] in {item["id"] for item in listed}
