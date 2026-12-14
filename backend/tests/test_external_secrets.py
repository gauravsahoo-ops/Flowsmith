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


def test_reference_detection_and_no_partial_replacement(monkeypatch):
    monkeypatch.setenv("FLOWSMITH_TEST_SECRET", "value")
    assert has_refs("prefix-${secret:FLOWSMITH_TEST_SECRET}-suffix") is True
    assert resolve_refs("prefix-${secret:FLOWSMITH_TEST_SECRET}-suffix") == "prefix-value-suffix"
    assert has_refs("plain value") is False
