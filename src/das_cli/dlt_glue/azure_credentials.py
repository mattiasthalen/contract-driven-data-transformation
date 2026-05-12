"""Translate das-cli's AzureCredentials into dlt's typed Azure credential classes
and into adlfs kwargs. See ADR-0020 Decision D.

dlt's typed credentials produce the right storage_options for both Python adlfs
(landing reads/writes) and the Rust object_store crate (Delta writer). das-cli
does not own storage_options plumbing — this module just produces the typed dlt
instances and the adlfs kwargs.
"""

from __future__ import annotations

from typing import Any

from dlt.common.configuration.specs import (
    AzureCredentials as DltAzureCredentials,
)
from dlt.common.configuration.specs import (
    AzureServicePrincipalCredentialsWithoutDefaults,
)

from das_cli.models.das_yaml import AzureDefaultAuth, AzureServicePrincipalAuth


def build_dlt_azure_credentials(
    creds: AzureServicePrincipalAuth | AzureDefaultAuth,
) -> DltAzureCredentials | AzureServicePrincipalCredentialsWithoutDefaults:
    """Build the dlt credentials object the filesystem destination expects.

    Service-principal → `AzureServicePrincipalCredentialsWithoutDefaults`
        (explicit values, no fallback).
    Default          → `AzureCredentials` (DefaultAzureCredential chain — env vars,
                                           managed identity, az CLI, dev tools).
    """
    if isinstance(creds, AzureServicePrincipalAuth):
        return AzureServicePrincipalCredentialsWithoutDefaults(
            azure_tenant_id=creds.tenant_id,
            azure_client_id=creds.client_id,
            azure_client_secret=creds.client_secret,
        )
    # AzureDefaultAuth — dlt's AzureCredentials wraps DefaultAzureCredential.
    return DltAzureCredentials()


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
