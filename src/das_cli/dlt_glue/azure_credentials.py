"""Translate das-cli's AzureCredentials into dlt's typed Azure credential classes
and into adlfs kwargs. See ADR-0020 Decision D.

dlt's typed credentials produce the right storage_options for both Python adlfs
(landing reads/writes) and the Rust object_store crate (Delta writer). das-cli
does not own storage_options plumbing — this module just produces the typed dlt
instances and the adlfs kwargs.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from dlt.common.configuration.specs import (
    AzureCredentials as DltAzureCredentials,
)
from dlt.common.configuration.specs import (
    AzureServicePrincipalCredentialsWithoutDefaults,
)

from das_cli.models.das_yaml import AzureDefaultAuth, AzureServicePrincipalAuth


def _account_name_from_url(url: str) -> str:
    """Derive the Azure storage account name from an ABFS URL.

    OneLake (`abfss://<workspace>@onelake.dfs.fabric.microsoft.com/...`) → `onelake`.
    ADLS Gen2 (`abfss://<container>@<account>.dfs.core.windows.net/...`) → `<account>`.
    Both are the first dotted segment of the URL's host.
    """
    host = urlparse(url).hostname or ""
    return host.split(".", 1)[0]


def _account_host_from_url(url: str) -> str | None:
    """Return a non-default account host (full FQDN) for non-Azure-public endpoints.

    For standard ADLS Gen2 hosts (`<account>.dfs.core.windows.net` /
    `.blob.core.windows.net`) dlt builds the endpoint from
    `azure_storage_account_name` and returns to its defaults — no override
    needed.

    For OneLake (`onelake.dfs.fabric.microsoft.com`) and other custom Azure
    endpoints, dlt's default endpoint construction (`<account>.dfs.core.windows.net`)
    is wrong — Azure rejects the request as `AccountIsDisabled`. Returning
    the full host here populates dlt's `azure_account_host` field, which
    overrides the default endpoint.
    """
    host = urlparse(url).hostname or ""
    if not host:
        return None
    standard_suffixes = (".dfs.core.windows.net", ".blob.core.windows.net")
    if any(host.endswith(s) for s in standard_suffixes):
        return None
    return host


def build_dlt_azure_credentials(
    creds: AzureServicePrincipalAuth | AzureDefaultAuth,
    *,
    bucket_url: str,
) -> DltAzureCredentials | AzureServicePrincipalCredentialsWithoutDefaults:
    """Build the dlt credentials object the filesystem destination expects.

    Service-principal → `AzureServicePrincipalCredentialsWithoutDefaults`
        (explicit values, no fallback).
    Default          → `AzureCredentials` (DefaultAzureCredential chain — env vars,
                                           managed identity, az CLI, dev tools).

    `azure_storage_account_name` is derived from `bucket_url`'s host and set on
    the credentials object. dlt's config-resolver treats a None-valued field as
    "unresolved" and falls back to env-var lookups under its own naming
    convention (`DESTINATION__FILESYSTEM__CREDENTIALS__AZURE_STORAGE_ACCOUNT_NAME`
    et al.) — which would otherwise mask everything we set explicitly.

    For non-Azure-public endpoints (notably OneLake's
    `onelake.dfs.fabric.microsoft.com`), `azure_account_host` is also set so
    dlt routes requests to the correct endpoint instead of the default
    `<account>.dfs.core.windows.net`.
    """
    account = _account_name_from_url(bucket_url)
    account_host = _account_host_from_url(bucket_url)
    extra: dict[str, Any] = {"azure_storage_account_name": account}
    if account_host is not None:
        extra["azure_account_host"] = account_host
    if isinstance(creds, AzureServicePrincipalAuth):
        return AzureServicePrincipalCredentialsWithoutDefaults(
            azure_tenant_id=creds.tenant_id,
            azure_client_id=creds.client_id,
            azure_client_secret=creds.client_secret,
            **extra,
        )
    # AzureDefaultAuth — dlt's AzureCredentials wraps DefaultAzureCredential.
    return DltAzureCredentials(**extra)


def _adlfs_storage_options(
    creds: AzureServicePrincipalAuth | AzureDefaultAuth | None,
) -> dict[str, Any]:
    """Map AzureCredentials to adlfs's `AzureBlobFileSystem` kwargs.

    Used by `landing_fs` for direct fsspec construction (P2 reads). dlt's
    `to_adlfs_credentials()` does the equivalent translation internally for
    its own filesystem destination; we reproduce a minimal subset for the
    read path because dlt does not expose its filesystem reader for arbitrary
    use.
    """
    if creds is None:
        return {}
    if isinstance(creds, AzureServicePrincipalAuth):
        return {
            "tenant_id": creds.tenant_id,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
        }
    # Default chain — adlfs picks up env vars / az CLI / MI when anon=False.
    return {"anon": False}
