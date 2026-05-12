"""Unit tests for AzureCredentials Pydantic models and is_azure_url."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from das_cli.models.das_yaml import (
    AzureDefaultAuth,
    AzureServicePrincipalAuth,
    is_azure_url,
    parse_azure_credentials,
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
    out = parse_azure_credentials({"some": "thing"}, "./landing")
    assert out is None


def test_parse_service_principal() -> None:
    out = parse_azure_credentials(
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
    out = parse_azure_credentials(
        {"auth": "default"},
        "abfss://lake@acct.dfs.core.windows.net/path",
    )
    assert isinstance(out, AzureDefaultAuth)


def test_parse_empty_creds_on_azure_url_raises() -> None:
    with pytest.raises(ValidationError):
        parse_azure_credentials({}, "abfss://lake@acct.dfs.core.windows.net/path")


def test_parse_missing_sp_field_raises() -> None:
    with pytest.raises(ValidationError):
        parse_azure_credentials(
            {"auth": "service_principal", "tenant_id": "tid", "client_id": "cid"},
            "abfss://lake@acct.dfs.core.windows.net/path",
        )


def test_parse_extra_field_in_default_raises() -> None:
    with pytest.raises(ValidationError):
        parse_azure_credentials(
            {"auth": "default", "tenant_id": "tid"},
            "abfss://lake@acct.dfs.core.windows.net/path",
        )


def test_build_dlt_creds_service_principal_returns_typed_class() -> None:
    from dlt.common.configuration.specs import (
        AzureServicePrincipalCredentialsWithoutDefaults,
    )

    from das_cli.dlt_glue.azure_credentials import build_dlt_azure_credentials

    auth = AzureServicePrincipalAuth(
        auth="service_principal",
        tenant_id="tid",
        client_id="cid",
        client_secret="secret",
    )
    out = build_dlt_azure_credentials(
        auth, bucket_url="abfss://lake@acct.dfs.core.windows.net/warehouse"
    )
    assert isinstance(out, AzureServicePrincipalCredentialsWithoutDefaults)
    assert out.azure_tenant_id == "tid"
    assert out.azure_client_id == "cid"
    assert out.azure_client_secret == "secret"
    assert out.azure_storage_account_name == "acct"


def test_build_dlt_creds_default_returns_dlt_azure_credentials_for_adls() -> None:
    """For standard ADLS Gen2 + default auth: AzureCredentials (default chain)."""
    from dlt.common.configuration.specs import AzureCredentials as DltAzureCredentials

    from das_cli.dlt_glue.azure_credentials import build_dlt_azure_credentials

    auth = AzureDefaultAuth(auth="default")
    out = build_dlt_azure_credentials(
        auth, bucket_url="abfss://lake@acct.dfs.core.windows.net/landing"
    )
    assert isinstance(out, DltAzureCredentials)
    assert out.azure_storage_account_name == "acct"


def test_build_dlt_creds_onelake_returns_bearer_token_creds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OneLake URL → AzureCredentialsWithoutDefaults with sas_token (bearer)."""
    from dlt.common.configuration.specs import (
        AzureCredentialsWithoutDefaults as DltAzureCredentialsWithoutDefaults,
    )

    from das_cli.dlt_glue import azure_credentials as ac_mod

    class _FakeToken:
        token = "fake-bearer-jwt"

    class _FakeCred:
        def get_token(self, scope: str) -> _FakeToken:
            assert scope == "https://storage.azure.com/.default"
            return _FakeToken()

    # Mock both ClientSecretCredential and DefaultAzureCredential at the
    # module-level azure.identity import inside _acquire_storage_bearer_token.
    import azure.identity

    monkeypatch.setattr(azure.identity, "ClientSecretCredential", lambda **kw: _FakeCred())
    monkeypatch.setattr(azure.identity, "DefaultAzureCredential", lambda: _FakeCred())

    sp = AzureServicePrincipalAuth(
        auth="service_principal", tenant_id="t", client_id="c", client_secret="s"
    )
    onelake_url = "abfss://ws@onelake.dfs.fabric.microsoft.com/lh/Files/landing"
    out_sp = ac_mod.build_dlt_azure_credentials(sp, bucket_url=onelake_url)
    assert isinstance(out_sp, DltAzureCredentialsWithoutDefaults)
    assert out_sp.azure_storage_account_name == "onelake"
    assert out_sp.azure_account_host == "onelake.dfs.fabric.microsoft.com"
    assert str(out_sp.azure_storage_sas_token) == "fake-bearer-jwt"

    default = AzureDefaultAuth(auth="default")
    out_default = ac_mod.build_dlt_azure_credentials(default, bucket_url=onelake_url)
    assert isinstance(out_default, DltAzureCredentialsWithoutDefaults)
    assert str(out_default.azure_storage_sas_token) == "fake-bearer-jwt"


def test_is_fabric_url() -> None:
    from das_cli.dlt_glue.azure_credentials import is_fabric_url

    assert is_fabric_url("abfss://ws@onelake.dfs.fabric.microsoft.com/lh/Files") is True
    assert is_fabric_url("abfss://lake@acct.dfs.core.windows.net/landing") is False
    assert is_fabric_url("./landing") is False


def test_build_deltalake_storage_options_for_onelake() -> None:
    from das_cli.dlt_glue.azure_credentials import build_deltalake_storage_options

    class _FakeCreds:
        azure_storage_sas_token = "fake-bearer-jwt"

    opts = build_deltalake_storage_options(
        "abfss://ws@onelake.dfs.fabric.microsoft.com/lh/Tables", _FakeCreds()
    )
    assert opts == {"use_fabric_endpoint": "true", "bearer_token": "fake-bearer-jwt"}


def test_build_deltalake_storage_options_none_for_adls() -> None:
    from das_cli.dlt_glue.azure_credentials import build_deltalake_storage_options

    class _FakeCreds:
        azure_storage_sas_token = None

    assert (
        build_deltalake_storage_options(
            "abfss://lake@acct.dfs.core.windows.net/warehouse", _FakeCreds()
        )
        is None
    )


def test_adlfs_storage_options_service_principal() -> None:
    from das_cli.dlt_glue.azure_credentials import _adlfs_storage_options

    auth = AzureServicePrincipalAuth(
        auth="service_principal",
        tenant_id="tid",
        client_id="cid",
        client_secret="secret",
    )
    assert _adlfs_storage_options(auth) == {
        "tenant_id": "tid",
        "client_id": "cid",
        "client_secret": "secret",
    }


def test_adlfs_storage_options_default() -> None:
    from das_cli.dlt_glue.azure_credentials import _adlfs_storage_options

    assert _adlfs_storage_options(AzureDefaultAuth(auth="default")) == {"anon": False}


def test_adlfs_storage_options_none() -> None:
    from das_cli.dlt_glue.azure_credentials import _adlfs_storage_options

    assert _adlfs_storage_options(None) == {}
