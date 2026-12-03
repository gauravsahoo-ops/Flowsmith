"""Tests for the live connector certification harness.

These tests are offline: they inject a fake executor and fake metadata, so no
connector, network, or credential is touched. They prove that PASS is emitted
only for a validated live response, that failures/skips stay truthful, and
that secrets do not reach JSON or Markdown evidence.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "backend" / "scripts" / "live_connector_certification.py"


def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "live_connector_certification_under_test", SCRIPT
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve string annotations through sys.modules; register the
    # module before executing it so the harness can define its dataclasses.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lcc = _load_harness()
FIXED_TIME = "2026-12-01T12:00:00+00:00"


def meta(key: str, kind: str = "native", auth: str = "test auth") -> object:
    return lcc.ConnectorMeta(
        connector_key=key,
        display_name=key.title(),
        implementation_kind=kind,
        auth_requirement=auth,
    )


class FakeExecutor:
    """Deterministic executor that records whether it was called."""

    def __init__(
        self,
        *,
        operation_result: object = None,
        test_result: object = None,
        health_result: object = None,
        error: BaseException | None = None,
    ) -> None:
        self.operation_result = operation_result
        self.test_result = test_result
        self.health_result = health_result
        self.error = error
        self.calls: list[tuple[str, str, dict]] = []

    async def test_connection(self, connector_key, credentials, timeout):
        self.calls.append(("test_connection", connector_key, dict(credentials)))
        if self.error:
            raise self.error
        return self.test_result

    async def execute_operation(
        self, connector_key, operation, params, credentials, timeout
    ):
        self.calls.append((operation, connector_key, dict(credentials)))
        if self.error:
            raise self.error
        return self.operation_result

    async def health_check(self, connector_key, credentials, timeout):
        self.calls.append(("health_check", connector_key, dict(credentials)))
        if self.error:
            raise self.error
        return self.health_result


def run(coro):
    return asyncio.run(coro)


def _report(probe_name, executor, config=None, metadata=None, probes=None):
    probe = lcc.ALL_PROBES[probe_name]
    return run(
        lcc.certify(
            probes or [probe],
            config=config or {},
            timeout=5.0,
            executor=executor,
            metadata=metadata or {probe_name: meta(probe_name)},
            generated_at=FIXED_TIME,
        )
    )


def test_dry_run_plans_checks_without_network():
    probes = [
        lcc.PUBLIC_PROBES["frankfurter"],
        lcc.ENTERPRISE_PROBES["github"],
    ]
    metadata = {
        "frankfurter": meta("frankfurter", "native"),
        "github": meta("github", "native"),
    }
    plans = lcc.build_planned_checks(probes, config={}, metadata=metadata)

    assert len(plans) == 2
    assert plans[0].credential_status == "not_required"
    assert plans[0].skip_reason is None
    assert plans[0].target_host == "api.frankfurter.dev"
    assert plans[1].credential_status == "missing"
    assert plans[1].skip_reason is not None
    assert "no credential configuration" in plans[1].skip_reason
    assert plans[1].target_host == "api.github.com"


def test_certification_executor_adapts_payload_for_native_batch_connectors():
    class FakeConnector:
        spec = object()

        def __init__(self):
            self.captured = None

        async def op_execute(self, operation, payload, context):
            self.captured = (operation, payload, context)
            return {"ok": True}

    class FakeRegistry:
        def __init__(self, connector):
            self.connector = connector

        def get(self, key):
            return self.connector if key == "native_probe" else None

    connector = FakeConnector()
    executor = object.__new__(lcc.RegistryProbeExecutor)
    executor._registry = FakeRegistry(connector)
    result = run(
        executor.execute_operation(
            "native_probe", "get_item", {"id": 7}, {"token": "secret"}, 5.0
        )
    )

    assert result == {"ok": True}
    operation, payload, context = connector.captured
    assert operation == "get_item"
    assert payload == {"params": {"id": 7}}
    assert context == {"credentials": {"native_probe": {"token": "secret"}}}


def test_valid_public_response_is_pass_with_shape_and_host_only():
    executor = FakeExecutor(
        operation_result={
            "success": True,
            "connector": "frankfurter",
            "operation": "get_latest",
            "status_code": 200,
            "data": {"base": "EUR", "date": "2026-12-01", "rates": {"USD": 1.1}},
        }
    )
    report = _report("frankfurter", executor)

    assert report["summary"] == {"total": 1, "pass": 1, "fail": 0, "skipped": 0}
    row = report["connectors"][0]
    assert row["status"] == "PASS"
    assert row["operations_tested"] == ["get_latest"]
    assert row["request_target"] == "api.frankfurter.dev"
    assert row["http_status"] == 200
    assert row["error_class"] == "NONE"
    assert row["latency_ms"] is not None
    assert row["response_shape"]["data"]["keys"] == ["base", "date", "rates"]
    assert executor.calls and executor.calls[0][0] == "get_latest"


def test_empty_response_is_fail_never_pass():
    executor = FakeExecutor(
        operation_result={
            "success": True,
            "connector": "frankfurter",
            "operation": "get_latest",
            "status_code": 200,
            "data": {},
        }
    )
    report = _report("frankfurter", executor)
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["error_class"] == "EMPTY_RESPONSE"
    assert "empty" in row["reason"].lower()
    assert report["summary"]["pass"] == 0


def test_missing_expected_key_is_fail_never_pass():
    executor = FakeExecutor(
        operation_result={
            "success": True,
            "status_code": 200,
            "data": {"date": "2026-12-01", "rates": {}},
        }
    )
    report = _report("frankfurter", executor)
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["error_class"] == "RESPONSE_SHAPE"
    assert "base" in row["reason"]


def test_http_error_maps_to_auth_error_class():
    executor = FakeExecutor(
        operation_result={
            "success": True,
            "status_code": 401,
            "data": {"message": "bad token"},
        }
    )
    report = _report("frankfurter", executor)
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["http_status"] == 401
    assert row["error_class"] == "AUTH_FAILED"


def test_network_exception_is_fail_and_secret_safe():
    class FakeConnectorError(Exception):
        code = "CONNECTOR_UNAVAILABLE"

    secret = "super-secret-token-value-12345"
    executor = FakeExecutor(
        error=FakeConnectorError(
            f"request to https://api.example.com/v1?access_token={secret} failed; "
            f"Authorization: Bearer {secret}"
        )
    )
    report = _report("frankfurter", executor)
    row = report["connectors"][0]
    serialized = json.dumps(report)

    assert row["status"] == "FAIL"
    assert row["error_class"] == "UNAVAILABLE"
    assert secret not in serialized
    assert "?" not in row["reason"]
    assert "api.example.com" in row["reason"]


def test_missing_enterprise_credentials_skips_without_calling_connector():
    executor = FakeExecutor(error=AssertionError("network must not run"))
    report = _report("github", executor)
    row = report["connectors"][0]

    assert row["status"] == "SKIPPED"
    assert row["error_class"] == "SKIPPED"
    assert "no credential configuration" in row["reason"]
    assert row["request_target"] == "api.github.com"
    assert executor.calls == []
    assert report["summary"] == {"total": 1, "pass": 0, "fail": 0, "skipped": 1}


def test_incomplete_enterprise_credentials_skip_without_network():
    executor = FakeExecutor(error=AssertionError("network must not run"))
    report = _report(
        "github",
        executor,
        config={"github": {"credentials": {"access_token": "   "}}},
    )
    row = report["connectors"][0]

    assert row["status"] == "SKIPPED"
    assert "incomplete" in row["reason"]
    assert "access_token" in row["reason"]
    assert executor.calls == []


def test_enterprise_test_connection_pass_uses_read_only_probe():
    executor = FakeExecutor(
        test_result={"ok": True, "message": "Successfully connected to GitHub."}
    )
    report = _report(
        "github",
        executor,
        config={"github": {"credentials": {"access_token": "ghp_test_token_1234567890"}}},
    )
    row = report["connectors"][0]
    serialized = json.dumps(report)

    assert row["status"] == "PASS"
    assert row["operations_tested"] == ["test_connection"]
    assert row["request_target"] == "api.github.com"
    assert executor.calls[0][0] == "test_connection"
    assert "ghp_test_token_1234567890" not in serialized


def test_test_connection_false_is_fail():
    executor = FakeExecutor(
        test_result={"ok": False, "message": "GitHub returned status 401: bad credentials"}
    )
    report = _report(
        "github",
        executor,
        config={"github": {"credentials": {"access_token": "ghp_bad"}}},
    )
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["error_class"] == "AUTH_FAILED"
    assert "401" in row["reason"]


def test_test_connection_without_ok_flag_is_fail():
    executor = FakeExecutor(test_result={"message": "looks fine"})
    report = _report(
        "github",
        executor,
        config={"github": {"credentials": {"access_token": "ghp_x"}}},
    )
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["error_class"] != "NONE"


def test_s3_health_check_false_is_fail():
    executor = FakeExecutor(
        health_result={"ok": False, "message": "S3 ListBuckets returned HTTP 403."}
    )
    report = _report(
        "s3",
        executor,
        config={
            "s3": {
                "credentials": {
                    "access_key_id": "AKIAIOSFODNN7EXAMPLE",
                    "secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                }
            }
        },
        metadata={"s3": meta("s3", "native")},
    )
    row = report["connectors"][0]

    assert row["status"] == "FAIL"
    assert row["error_class"] == "FORBIDDEN"


def test_coin_gecko_missing_required_credential_skips():
    executor = FakeExecutor(error=AssertionError("network must not run"))
    report = _report("coin_gecko", executor)
    row = report["connectors"][0]

    assert row["status"] == "SKIPPED"
    assert "api_key" in row["reason"]
    assert executor.calls == []


def test_redaction_removes_secrets_from_json_and_markdown(tmp_path):
    secret_values = [
        "plain-secret-abc",
        "ghp_abcdefghijklmnopqrstuvwxyz0123456789",
        "sk-live-abcdefghijklmnopqrstuvwxyz",
        "AKIAIOSFODNN7EXAMPLE",
    ]
    probe = lcc.ENTERPRISE_PROBES["github"]
    plan = lcc.PlannedCheck(
        probe=probe,
        meta=meta("github"),
        credentials={"access_token": "ghp_should_not_appear_anywhere"},
        credential_status="configured",
    )
    reason = (
        f"failed https://api.github.com/repos?access_token={secret_values[0]} "
        f"Authorization: Bearer {secret_values[1]} api_key={secret_values[2]} "
        f"aws_access_key_id={secret_values[3]} password=hunter2 cookie=sessionid"
    )
    evidence = lcc._evidence(
        plan,
        status="FAIL",
        timestamp=FIXED_TIME,
        latency_ms=12.5,
        http_status=None,
        response_shape={"type": "object", "keys": ["ok"]},
        error_class="AUTH_FAILED",
        reason=reason,
    )
    report = lcc.build_report(
        [evidence], timeout=5.0, selection=["github"], generated_at=FIXED_TIME
    )
    json_path = tmp_path / "evidence.json"
    md_path = tmp_path / "evidence.md"
    lcc.write_reports(report, json_path, md_path)

    json_text = json_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")

    # Both artifacts must be valid/readable and free of every secret.
    parsed = json.loads(json_text)
    assert parsed["summary"]["fail"] == 1
    for secret in secret_values + ["hunter2", "sessionid", "ghp_should_not_appear_anywhere"]:
        assert secret not in json_text
        assert secret not in md_text
    # The host survives, but the query string does not.
    assert "api.github.com" in json_text
    assert "access_token=" not in json_text
    assert "?" not in parsed["connectors"][0]["reason"]
    # Markdown contains the explicit non-live disclaimer.
    assert "Contract and mock test suites are not live certification" in md_text


def test_redact_value_masks_sensitive_keys_recursively():
    payload = {
        "access_token": "should-disappear",
        "nested": {
            "password": "also-disappear",
            "safe": "keep-me",
            "items": [{"client_secret": "gone", "name": "visible"}],
        },
    }
    redacted = lcc.redact_value(payload)
    serialized = json.dumps(redacted)

    assert "should-disappear" not in serialized
    assert "also-disappear" not in serialized
    assert "gone" not in serialized
    assert redacted["nested"]["safe"] == "keep-me"
    assert redacted["nested"]["items"][0]["name"] == "visible"
    assert redacted["access_token"] == lcc.REDACTED


def test_config_env_placeholder_and_yaml_loading(tmp_path, monkeypatch):
    monkeypatch.setenv("CERT_GITHUB_TOKEN", "ghp_from_environment")
    config_path = tmp_path / "credentials.yaml"
    config_path.write_text(
        "connectors:\n"
        "  github:\n"
        "    credentials:\n"
        "      access_token: ${CERT_GITHUB_TOKEN}\n",
        encoding="utf-8",
    )
    config = lcc.load_config(config_path)
    assert config["github"]["credentials"]["access_token"] == "ghp_from_environment"


def test_config_parse_error_never_echoes_file_contents(tmp_path):
    secret = "ghp_secret_that_must_not_be_echoed_1234567890"
    config_path = tmp_path / "broken.json"
    config_path.write_text('{"github": {"access_token": "' + secret + '"', encoding="utf-8")

    with pytest.raises(lcc.ConfigError) as excinfo:
        lcc.load_config(config_path)
    assert secret not in str(excinfo.value)
    assert "invalid JSON" in str(excinfo.value)


def test_unknown_connector_is_a_usage_error(capsys):
    exit_code = lcc.main(["--connector", "not_a_real_connector"])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "unknown connector" in captured.err
    assert "not_a_real_connector" in captured.err


def test_dry_run_cli_writes_no_report(tmp_path, capsys):
    report_path = tmp_path / "should_not_exist.json"
    markdown_path = tmp_path / "should_not_exist.md"
    exit_code = lcc.main(
        [
            "--all-public",
            "--dry-run",
            "--report",
            str(report_path),
            "--markdown",
            str(markdown_path),
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "DRY RUN" in captured.out
    assert "No report was written" in captured.out
    assert not report_path.exists()
    assert not markdown_path.exists()
