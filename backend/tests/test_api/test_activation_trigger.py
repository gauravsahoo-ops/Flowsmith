"""Activation requires a real event trigger; manual runs stay available."""

from __future__ import annotations

from tests.test_api.conftest import auth_headers, make_workflow, register


def _setup(client, email: str = "activation@example.com") -> dict:
    return auth_headers(register(client, email=email)["token"])


def _schedule_node() -> dict:
    return {
        "id": "schedule_1",
        "type": "schedule",
        "parameters": {
            "rules": [{"id": "r1", "interval": "minutes", "value": 5, "timezone": "UTC"}],
        },
    }


def _workflow_with_schedule(workflow_id: str = "wf_scheduled") -> dict:
    wf = make_workflow(workflow_id=workflow_id, name="Scheduled workflow")
    wf["nodes"].append(_schedule_node())
    wf["connections"].append({"source": "schedule_1", "target": "transform"})
    return wf


def test_activation_without_trigger_is_rejected_with_recommendations(client):
    headers = _setup(client)
    wf = make_workflow("wf_no_trigger", "Manual only")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    readiness = client.get(
        "/api/workflows/wf_no_trigger/activation-readiness", headers=headers
    ).json()["data"]
    assert readiness["can_activate"] is False
    assert readiness["manual_run_available"] is True
    assert readiness["recommended_triggers"][0]["type"] == "schedule"

    resp = client.patch(
        "/api/workflows/wf_no_trigger/active", json={"active": True}, headers=headers
    )
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "TRIGGER_REQUIRED"
    assert detail["manual_run_available"] is True
    assert {item["type"] for item in detail["recommended_triggers"]} >= {"schedule", "webhook"}

    saved = client.get("/api/workflows/wf_no_trigger", headers=headers).json()["data"]
    assert saved["active"] is False


def test_one_click_trigger_replaces_manual_trigger_and_activates(client):
    headers = _setup(client, "activation-add@example.com")
    wf = make_workflow("wf_add_trigger", "Manual only")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    bad = client.post(
        "/api/workflows/wf_add_trigger/activation-trigger",
        json={"trigger_type": "manual_trigger"},
        headers=headers,
    )
    assert bad.status_code == 422, bad.text

    resp = client.post(
        "/api/workflows/wf_add_trigger/activation-trigger",
        json={"trigger_type": "schedule"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert body["active"] is True
    assert body["trigger"]["type"] == "schedule"
    updated = body["workflow"]
    assert updated["active"] is True
    assert updated["version"] == 2
    types = [node["type"] for node in updated["nodes"]]
    assert "schedule" in types
    assert "manual_trigger" not in types
    schedule = next(node for node in updated["nodes"] if node["type"] == "schedule")
    assert any(
        conn["source"] == schedule["id"]
        and conn["target"] == "transform"
        and conn["targetHandle"] == "main"
        for conn in updated["connections"]
    )

    # Once armed, a normal toggle works without a second trigger.
    assert client.patch(
        "/api/workflows/wf_add_trigger/active", json={"active": False}, headers=headers
    ).status_code == 200
    assert client.patch(
        "/api/workflows/wf_add_trigger/active", json={"active": True}, headers=headers
    ).status_code == 200


def test_activation_trigger_accepts_custom_schedule_rules(client):
    headers = _setup(client, "activation-schedule-custom@example.com")
    wf = make_workflow("wf_custom_schedule", "Custom schedule")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    custom_rules = [
        {
            "id": "weekday_morning",
            "interval": "cron",
            "cron": "30 9 * * 1-5",
            "timezone": "Asia/Kolkata",
        },
        {
            "id": "friday_evening",
            "interval": "cron",
            "cron": "0 18 * * 5",
            "timezone": "Asia/Kolkata",
        },
    ]
    resp = client.post(
        "/api/workflows/wf_custom_schedule/activation-trigger",
        json={"trigger_type": "schedule", "parameters": {"rules": custom_rules}},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert body["active"] is True
    trigger = body["trigger"]
    assert trigger["type"] == "schedule"
    assert trigger["parameters"]["rules"] == next(
        node for node in body["workflow"]["nodes"] if node["type"] == "schedule"
    )["parameters"]["rules"]
    rules = trigger["parameters"]["rules"]
    assert [(rule["id"], rule["interval"], rule["cron"], rule["timezone"]) for rule in rules] == [
        ("weekday_morning", "cron", "30 9 * * 1-5", "Asia/Kolkata"),
        ("friday_evening", "cron", "0 18 * * 5", "Asia/Kolkata"),
    ]

    overview = client.get("/api/triggers/overview", headers=headers).json()["data"]
    assert overview["counts"]["schedules"] == 2
    scheduled = {
        (row["cron"], row["timezone"], row["interval_type"])
        for row in overview["schedules"]
    }
    assert ("30 9 * * 1-5", "Asia/Kolkata", "cron") in scheduled
    assert ("0 18 * * 5", "Asia/Kolkata", "cron") in scheduled


def test_activation_trigger_rejects_invalid_schedule_rules_atomically(client):
    headers = _setup(client, "activation-schedule-invalid@example.com")
    wf = make_workflow("wf_bad_schedule", "Bad schedule")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    resp = client.post(
        "/api/workflows/wf_bad_schedule/activation-trigger",
        json={
            "trigger_type": "schedule",
            "parameters": {
                "rules": [
                    {"id": "r1", "interval": "minutes", "value": 99, "timezone": "UTC"},
                ],
            },
        },
        headers=headers,
    )
    assert resp.status_code == 422, resp.text
    assert "Invalid schedule trigger configuration" in str(resp.json()["detail"])

    saved = client.get("/api/workflows/wf_bad_schedule", headers=headers).json()["data"]
    assert saved["active"] is False
    assert "manual_trigger" in {node["type"] for node in saved["nodes"]}
    assert "schedule" not in {node["type"] for node in saved["nodes"]}


def test_webhook_workflow_recommends_and_adds_a_webhook(client):
    headers = _setup(client, "activation-webhook@example.com")
    workflow_id = "wf_inbound_events"
    wf = {
        "id": workflow_id,
        "name": "Inbound order event webhook",
        "nodes": [
            {"id": "manual", "type": "manual_trigger", "parameters": {}},
            {"id": "respond", "type": "respond_to_webhook", "parameters": {}},
        ],
        "connections": [{"source": "manual", "target": "respond"}],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    readiness = client.get(
        f"/api/workflows/{workflow_id}/activation-readiness", headers=headers
    ).json()["data"]
    assert readiness["recommended_triggers"][0]["type"] == "webhook"

    resp = client.post(
        f"/api/workflows/{workflow_id}/activation-trigger",
        json={"trigger_type": "webhook"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["data"]["workflow"]
    webhook = next(node for node in updated["nodes"] if node["type"] == "webhook")
    assert len(webhook["parameters"]["path"]) >= 24
    assert webhook["parameters"]["method"] == "POST"
    assert any(
        conn["source"] == webhook["id"] and conn["target"] == "respond"
        for conn in updated["connections"]
    )


def test_saving_without_trigger_deactivates_a_live_workflow(client):
    headers = _setup(client, "activation-save@example.com")
    wf = _workflow_with_schedule("wf_live_trigger")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201
    assert client.patch(
        "/api/workflows/wf_live_trigger/active", json={"active": True}, headers=headers
    ).status_code == 200

    stripped = make_workflow("wf_live_trigger", "Scheduled workflow")
    resp = client.put("/api/workflows/wf_live_trigger", json=stripped, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["active"] is False
    assert body["meta"]["deactivated_for_missing_trigger"] is True
    assert client.get(
        "/api/workflows/wf_live_trigger", headers=headers
    ).json()["data"]["active"] is False


def test_error_handler_workflow_recommends_and_adds_error_trigger(client):
    headers = _setup(client, "activation-error-add@example.com")
    wf = make_workflow("wf_error_handler_add", "Global error handler")
    wf["nodes"][1]["id"] = "notify"
    wf["connections"] = [{"source": "trigger", "target": "notify"}]
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    readiness = client.get(
        "/api/workflows/wf_error_handler_add/activation-readiness", headers=headers
    ).json()["data"]
    assert readiness["recommended_triggers"][0]["type"] == "error_trigger"

    resp = client.post(
        "/api/workflows/wf_error_handler_add/activation-trigger",
        json={"trigger_type": "error_trigger"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    updated = resp.json()["data"]["workflow"]
    assert updated["active"] is True
    assert "error_trigger" in {node["type"] for node in updated["nodes"]}
    assert "manual_trigger" not in {node["type"] for node in updated["nodes"]}


def test_rolling_back_to_a_triggerless_version_disarms_the_workflow(client):
    headers = _setup(client, "activation-rollback@example.com")
    manual = make_workflow("wf_rollback_trigger", "Rollback trigger")
    assert client.post("/api/workflows", json=manual, headers=headers).status_code == 201
    scheduled = _workflow_with_schedule("wf_rollback_trigger")
    saved = client.put("/api/workflows/wf_rollback_trigger", json=scheduled, headers=headers)
    assert saved.status_code == 200, saved.text
    assert client.patch(
        "/api/workflows/wf_rollback_trigger/active", json={"active": True}, headers=headers
    ).status_code == 200

    rolled = client.post(
        "/api/workflows/wf_rollback_trigger/rollback",
        json={"version": 1},
        headers=headers,
    )
    assert rolled.status_code == 200, rolled.text
    body = rolled.json()
    assert body["data"]["active"] is False
    assert body["meta"]["deactivated_for_missing_trigger"] is True


def test_existing_event_triggers_are_ready_without_recommendations(client):
    headers = _setup(client, "activation-ready@example.com")
    wf = _workflow_with_schedule("wf_ready")
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201

    readiness = client.get(
        "/api/workflows/wf_ready/activation-readiness", headers=headers
    ).json()["data"]
    assert readiness["can_activate"] is True
    assert readiness["recommended_triggers"] == []
    assert readiness["activation_triggers"][0]["type"] == "schedule"
    assert client.patch(
        "/api/workflows/wf_ready/active", json={"active": True}, headers=headers
    ).status_code == 200


def test_error_trigger_counts_as_an_activation_source(client):
    headers = _setup(client, "activation-error@example.com")
    wf = {
        "id": "wf_error_handler_active",
        "name": "Error handler",
        "nodes": [
            {"id": "err", "type": "error_trigger", "parameters": {}},
            {"id": "log", "type": "set_data", "parameters": {"fields": {"ok": True}}},
        ],
        "connections": [{"source": "err", "target": "log"}],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201
    assert client.patch(
        "/api/workflows/wf_error_handler_active/active", json={"active": True}, headers=headers
    ).status_code == 200
