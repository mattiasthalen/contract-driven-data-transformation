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
    AzureCredentialsWithoutDefaults as DltAzureCredentialsWithoutDefaults,
)
from dlt.common.configuration.specs import (
    AzureServicePrincipalCredentialsWithoutDefaults,
)

from das_cli.models.das_yaml import AzureDefaultAuth, AzureServicePrincipalAuth

_STORAGE_SCOPE = "https://storage.azure.com/.default"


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


def _acquire_storage_bearer_token(
    creds: AzureServicePrincipalAuth | AzureDefaultAuth,
) -> str:
    """Acquire a bearer token for the Azure Storage audience from configured auth.

    Used for OneLake / Fabric where adlfs's native SP-auth flow doesn't route
    against the Fabric endpoint correctly. Token TTL is typically ~1 hour; for
    longer-running pipelines this becomes a known limitation (refresh would
    require das-cli to participate in dlt's per-request credential plumbing,
    which is out of scope today).
    """
    from azure.identity import ClientSecretCredential, DefaultAzureCredential

    if isinstance(creds, AzureServicePrincipalAuth):
        credential: Any = ClientSecretCredential(
            tenant_id=creds.tenant_id,
            client_id=creds.client_id,
            client_secret=creds.client_secret,
        )
    else:
        credential = DefaultAzureCredential()
    return credential.get_token(_STORAGE_SCOPE).token


def is_fabric_url(url: str) -> bool:
    """True for OneLake / Fabric URLs (non-standard Azure host).

    Practically: any Azure URL whose host is NOT `<account>.{dfs,blob}.core.windows.net`.
    """
    return _account_host_from_url(url) is not None


def build_dlt_azure_credentials(
    creds: AzureServicePrincipalAuth | AzureDefaultAuth,
    *,
    bucket_url: str,
) -> (
    DltAzureCredentials
    | DltAzureCredentialsWithoutDefaults
    | AzureServicePrincipalCredentialsWithoutDefaults
):
    """Build the dlt credentials object the filesystem destination expects.

    Three code paths:

    * **OneLake / Fabric** (`onelake.dfs.fabric.microsoft.com` etc.):
      acquire a bearer token from the configured auth and pass it as
      `azure_storage_sas_token` on an `AzureCredentialsWithoutDefaults`
      instance. adlfs's normal Azure-AD SP-auth flow doesn't route correctly
      against Fabric's endpoint (returns `IncorrectEndpointError`); the
      bearer-token-as-SAS-token path makes adlfs treat the token as an
      opaque Authorization-header value, which Fabric accepts.

    * **ADLS Gen2 with service-principal**: explicit SP fields on an
      `AzureServicePrincipalCredentialsWithoutDefaults` instance — adlfs
      handles the Azure-AD token-exchange natively for standard endpoints.

    * **ADLS Gen2 with default auth**: `AzureCredentials` (DefaultAzureCredential
      chain). dlt's `to_object_store_rs_credentials()` produces the right
      `azure_storage_token` for the Rust deltalake writer automatically.

    `azure_storage_account_name` is always set on the returned object: dlt's
    config-resolver treats a None field as "unresolved" and triggers env-var
    fallback under `DESTINATION__FILESYSTEM__CREDENTIALS__*` naming. We derive
    it from the URL host.
    """
    account = _account_name_from_url(bucket_url)
    account_host = _account_host_from_url(bucket_url)

    if account_host is not None:
        # OneLake / Fabric. Bearer-token path.
        token = _acquire_storage_bearer_token(creds)
        return DltAzureCredentialsWithoutDefaults(
            azure_storage_account_name=account,
            azure_account_host=account_host,
            azure_storage_sas_token=token,
        )

    # Standard ADLS Gen2.
    if isinstance(creds, AzureServicePrincipalAuth):
        return AzureServicePrincipalCredentialsWithoutDefaults(
            azure_tenant_id=creds.tenant_id,
            azure_client_id=creds.client_id,
            azure_client_secret=creds.client_secret,
            azure_storage_account_name=account,
        )
    return DltAzureCredentials(azure_storage_account_name=account)


def build_deltalake_storage_options(
    bucket_url: str, dlt_creds: object | None
) -> dict[str, str] | None:
    """Build `deltalake_storage_options` for Fabric URLs.

    Returns None for standard ADLS Gen2 — dlt's typed-credentials auto-bridge
    is sufficient (see ADR-0020 Decision D).

    For OneLake / Fabric, returns `{"use_fabric_endpoint": "true", "bearer_token": <token>}`.
    `use_fabric_endpoint` is honored by the Rust `object_store` crate via the
    deltalake Python wrapper; it switches the endpoint construction to use
    `<workspace>@onelake.dfs.fabric.microsoft.com` instead of the default
    `<account>.dfs.core.windows.net`. `bearer_token` is the same token we
    handed adlfs on the credentials object, so both Python and Rust paths
    authenticate against Fabric the same way.
    """
    if not is_fabric_url(bucket_url):
        return None
    sas_token = getattr(dlt_creds, "azure_storage_sas_token", None)
    opts: dict[str, str] = {"use_fabric_endpoint": "true"}
    if sas_token:
        # dlt may store TSecretValue (a subclass of str) — coerce to plain str.
        opts["bearer_token"] = str(sas_token)
    return opts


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
