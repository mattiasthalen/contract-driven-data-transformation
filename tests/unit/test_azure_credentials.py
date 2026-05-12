"""Unit tests for AzureCredentials Pydantic models and is_azure_url."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from das_cli.models.das_yaml import (
    AzureDefaultAuth,
    AzureServicePrincipalAuth,
    _parse_azure_credentials,
    is_azure_url,
)


def test_is_azure_url_matches_abfss() -> None:
    assert is_azure_url("abfss://lake@acct.dfs.core.windows.net/path") is True


def test_is_azure_url_matches_abfs() -> None:
    assert is_azure_url("abfs://lake@acct.dfs.core.windows.net/path") is True


def test_is_azure_url_matches_az() -> None:
    assert is_azure_url("az://lake/path") is True


def test_is_azure_url_rejects_local_file() -> None:
    assert is_azure_url("file:///tmp/landing") is False


def test_is_azure_url_rejects_bare_path() -> None:
    assert is_azure_url("./landing") is False


def test_is_azure_url_rejects_s3() -> None:
    assert is_azure_url("s3://bucket/key") is False


def test_parse_returns_none_for_non_azure_url() -> None:
    out = _parse_azure_credentials({"some": "thing"}, "./landing")
    assert out is None


def test_parse_service_principal() -> None:
    out = _parse_azure_credentials(
        {
            "auth": "service_principal",
            "tenant_id": "tid",
            "client_id": "cid",
            "client_secret": "secret",
        },
        "abfss://lake@acct.dfs.core.windows.net/path",
    )
    assert isinstance(out, AzureServicePrincipalAuth)
    assert out.tenant_id == "tid"
    assert out.client_id == "cid"
    assert out.client_secret == "secret"


def test_parse_default_auth() -> None:
    out = _parse_azure_credentials(
        {"auth": "default"},
        "abfss://lake@acct.dfs.core.windows.net/path",
    )
    assert isinstance(out, AzureDefaultAuth)


def test_parse_empty_creds_on_azure_url_raises() -> None:
    with pytest.raises(ValidationError):
        _parse_azure_credentials({}, "abfss://lake@acct.dfs.core.windows.net/path")


def test_parse_missing_sp_field_raises() -> None:
    with pytest.raises(ValidationError):
        _parse_azure_credentials(
            {"auth": "service_principal", "tenant_id": "tid", "client_id": "cid"},
            "abfss://lake@acct.dfs.core.windows.net/path",
        )


def test_parse_extra_field_in_default_raises() -> None:
    with pytest.raises(ValidationError):
        _parse_azure_credentials(
            {"auth": "default", "tenant_id": "tid"},
            "abfss://lake@acct.dfs.core.windows.net/path",
        )
