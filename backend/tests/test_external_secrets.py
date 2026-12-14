"""External secret references resolve at use time and never persist."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.credentials.external_secrets import (
    ExternalSecretError,
    has_refs,
    resolve_external_secret,
    resolve_refs,
)


def test_env_reference_resolves(monkeypatch):
    monkeypatch.setenv("FLOWSMITH_TEST_SECRET", "s3cret-value")
    assert resolve_external_secret("FLOWSMITH_TEST_SECRET") == "s3cret-value"
    assert resolve_refs({"api_key": "${secret:FLOWSMITH_TEST_SECRET}"}) == {
        "api_key": "s3cret-value"
    }


def test_file_reference_requires_configured_directory(monkeypatch, tmp_path: Path):
    secret_file = tmp_path / "mailchimp-key"
    secret_file.write_text("file-secret\n", encoding="utf-8")
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "external_secrets_dir", str(tmp_path), raising=False)
    assert resolve_external_secret("file/mailchimp-key") == "file-secret"
    assert resolve_external_secret("mailchimp-key") == "file-secret"


def test_missing_reference_is_an_error(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "external_secrets_dir", "", raising=False)
    with pytest.raises(ExternalSecretError):
        resolve_external_secret("DOES_NOT_EXIST_ANYWHERE")


def test_vault_reference_reads_kv_v2(monkeypatch):
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "vault_addr", "https://vault.example.com", raising=False)
    monkeypatch.setattr(settings, "vault_token", "test-token", raising=False)
    monkeypatch.setattr(settings, "vault_mount", "secret", raising=False)
    monkeypatch.setattr(settings, "vault_namespace", "", raising=False)

    import httpx

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"data": {"data": {"api_key": "vault-value"}}}

    seen = {}

    def fake_get(url, headers, timeout):
        seen["url"] = url
        seen["headers"] = headers
        return FakeResponse()

    monkeypatch.setattr(httpx, "get", fake_get)
    assert resolve_external_secret("vault/crm/hubspot#api_key") == "vault-value"
    assert seen["url"] == "https://vault.example.com/v1/secret/data/crm/hubspot"
    assert seen["headers"]["X-Vault-Token"] == "test-token"


def test_vault_reference_requires_field(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "vault_addr", "https://vault.example.com", raising=False)
    monkeypatch.setattr(get_settings(), "vault_token", "test-token", raising=False)
    with pytest.raises(ExternalSecretError):
        resolve_external_secret("vault/crm/hubspot")


def test_cloud_provider_dispatch(monkeypatch):
    from app.credentials import external_secrets

    monkeypatch.setattr(external_secrets, "_read_aws", lambda path, field, config=None: f"aws:{path}:{field}")
    monkeypatch.setattr(external_secrets, "_read_azure", lambda path, field, config=None: f"azure:{path}:{field}")
    monkeypatch.setattr(external_secrets, "_read_gcp", lambda path, field, config=None: f"gcp:{path}:{field}")
    monkeypatch.setattr(external_secrets, "_read_infisical", lambda path, field, config=None: f"infisical:{path}:{field}")
    monkeypatch.setattr(external_secrets, "_read_1password", lambda vault, item, field, config=None: f"1p:{vault}:{item}:{field}")

    assert external_secrets.resolve_external_secret("aws/prod/crm#api_key") == "aws:prod/crm:api_key"
    assert external_secrets.resolve_external_secret("azure/crm#api_key") == "azure:crm:api_key"
    assert external_secrets.resolve_external_secret("gcp/crm#api_key") == "gcp:crm:api_key"
    assert external_secrets.resolve_external_secret("infisical/crm#api_key") == "infisical:crm:api_key"
    assert external_secrets.resolve_external_secret("1password/Vault/Item#api_key") == "1p:Vault:Item:api_key"


def test_unsupported_provider_is_rejected():
    with pytest.raises(ExternalSecretError):
        resolve_external_secret("unknown/path#field")


def test_reference_detection_and_no_partial_replacement(monkeypatch):
    monkeypatch.setenv("FLOWSMITH_TEST_SECRET", "value")
    assert has_refs("prefix-${secret:FLOWSMITH_TEST_SECRET}-suffix") is True
    assert resolve_refs("prefix-${secret:FLOWSMITH_TEST_SECRET}-suffix") == "prefix-value-suffix"
    assert has_refs("plain value") is False
