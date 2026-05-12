# 0020. Cloud-backed Delta and abfss landing via Azure auth

- **Status:** Supersedes ADR-0017
- **Date:** 2026-05-12
- **Deciders:** mattiasthalen

## Context

ADR-0017 introduced the `delta` destination as a thin alias for
`dlt.destinations.filesystem(table_format="delta")` and explicitly scoped out
cloud-backed Delta:

> Cloud-backed Delta (S3/GCS/Azure) is out of scope. `bucket_url` accepts
> cloud URLs in dlt's filesystem destination, but das-cli has not verified
> authentication, retry, or eventual-consistency behavior in those modes.

ADR-0019 took the same posture for landing: `extract --full` raised
`NotImplementedError` for remote `bucket_url` schemes "until cloud-landing
support lands".

The use case driving this ADR is Microsoft Fabric OneLake — users want to
land raw JSONL into a Lakehouse's `Files/` area and write Delta tables into
its `Tables/` area, with Azure AD authentication. ADLS Gen2 has the same
URL shape (`abfss://`) and the same authentication surface, so supporting
OneLake generalises to "abfss with Azure auth".

Three sub-decisions are entangled and resolved together below:

1. Whether to keep the `delta` alias or introduce a new destination name.
2. How Azure credentials surface in `das.yaml`.
3. How the read sides of P1 and P2 (currently `Path.rglob`) reach landing
   files when landing lives in abfss.

## Decision

**Decision A: extend the existing `delta` destination to accept `abfss://`
bucket URLs.** No new destination name. `_build_destination`'s delta branch
forwards `credentials` to `dlt.destinations.filesystem(...)` verbatim when
the bucket URL is cloud. A bare path remains a valid bucket URL for local
Delta. The verified shape for cloud Delta is: `bucket_url` is either an
ADLS Gen2 endpoint
(`abfss://<container>@<account>.dfs.core.windows.net/<path>`) or a Fabric
OneLake endpoint
(`abfss://<workspace>@onelake.dfs.fabric.microsoft.com/<lakehouse>.Lakehouse/Tables`).

**Decision B: landing's `bucket_url` may also be abfss.** P1 already
forwarded `landing.credentials` to dlt's filesystem destination on the
write side; the read side (post-run row counting in `extract.py`, and P2's
`_iter_landing` / `count_landing_rows` in `load.py`) is rewritten on top of
fsspec so the same code path serves local and abfss URLs. ADR-0019's
remote-landing `NotImplementedError` in `reset_extract_state` is removed
and replaced with fsspec-based deletion of the three `_dlt_*` state
directories — the deferred-work caveat in ADR-0019 is now satisfied.

**Decision C: Azure credentials are an untyped `dict[str, Any]`,
documented keys.** Two first-class auth modes:

- *Service principal:* `azure_storage_account_name` plus
  `azure_tenant_id` + `azure_client_id` + `azure_client_secret`.
- *DefaultAzureCredential chain:* `azure_storage_account_name` alone (or
  with `use_default_credential: true` for explicitness). At
  destination-build time, when only `azure_storage_account_name` is
  present, das-cli constructs `azure.identity.DefaultAzureCredential()`
  and passes it as the dlt credentials object — this picks up Azure CLI
  login, managed identity, or AZURE_* env vars per `azure-identity`'s
  documented chain.

Storage-account-key auth is explicitly **not** wired up: OneLake rejects
non-AAD auth, and exposing key auth would invite mixed configurations.
Generic ADLS users who need key auth can drop down to dlt's native
credentials by setting environment variables that `dlt.destinations.filesystem`
already reads — that path is outside the verified surface but not blocked.

**Decision D: Fabric schema-enabled Lakehouse layout is achieved by
convention, not by a new dlt knob.** dlt's filesystem destination lays out
files as `bucket_url/<dataset_name>/<table_name>/...`. das-cli already sets
`dataset_name = das__<source>` (the dataset prefix). When the user points
`bucket_url` at `.../Lakehouse/Tables`, the resulting `Tables/das__<source>/<table>/`
layout is exactly what Fabric's schema-enabled Lakehouse (preview) reads as
`das__<source>.<table>`. No code change is required for this layout — the
ADR documents it so the convention is intentional rather than incidental.

## Alternatives considered

- **Introduce a new `adls` or `onelake` destination name.** Rejected: the
  underlying dlt machinery (filesystem + table_format=delta) is identical;
  a second name would imply a separately verified pipeline. The verified
  contract is "`delta` destination over local or abfss bucket URLs", which
  is one branch in `_build_destination`.
- **Typed `AzureCredentials` pydantic model with `mode` literal.**
  Rejected for now: consistent with how `duckdb` and `ducklake`
  credentials are modelled (open `dict[str, Any]`, validated at
  destination-build time). Promote to a typed model if the surface grows
  a third auth shape.
- **Storage-account-key auth as a first-class mode.** Rejected: OneLake
  does not accept it; supporting it only for generic ADLS would surface a
  mode that silently fails on OneLake URLs.
- **Defer landing on abfss; P2 only.** Rejected: would force users
  targeting OneLake to keep landing on a local volume, defeating the
  end-to-end Fabric story.
- **Open-coded path traversal with conditional branches per URL scheme.**
  Rejected in favour of fsspec, which dlt already pulls in transitively
  and which uniformly handles local + abfss URLs.

## Consequences

- ADR-0017's "cloud Delta out of scope" line no longer holds. The
  superseding-by-this-ADR Status field on 0017 records the lift.
- ADR-0019's `reset_extract_state` `NotImplementedError` for remote
  landing is removed in this ADR's implementation. ADR-0019's two-flag
  decision (`--extract-full` / `--load-full`) is untouched.
- `dlt[az]` and `azure-identity` are added to dependencies. `adlfs` is
  pulled transitively by `dlt[az]`.
- `azure-identity` is imported lazily (only when credentials lack a
  client secret and the destination is cloud); workspaces that don't use
  abfss don't pay the import cost.
- Verification surface:
  - **Local Delta:** unchanged; existing integration tests cover it.
  - **abfss against Azurite:** new integration tests gated on the
    `AZURITE_BLOB_ENDPOINT` env var. Cover write + read + change
    detection (`delta_scan` via `pipeline.sql_client()`) + `--full`
    state reset over abfss.
  - **OneLake:** not automatable in CI. Manual-verification recipe:
    create a Fabric workspace + schema-enabled Lakehouse + service
    principal with Storage Blob Data Contributor on the workspace,
    point `landing.bucket_url` at
    `abfss://<ws>@onelake.dfs.fabric.microsoft.com/<lh>.Lakehouse/Files/landing`
    and `target.credentials.bucket_url` at
    `abfss://<ws>@onelake.dfs.fabric.microsoft.com/<lh>.Lakehouse/Tables`,
    run `das ingest <source>`, confirm the resulting tables appear in
    the Lakehouse SQL endpoint under schema `das__<source>`.
- Fabric schema-enabled Lakehouse is in preview. If Microsoft changes the
  layout convention (e.g., requires per-table metadata), the change
  surfaces in the manual-verification recipe and a follow-up ADR.
- `_iter_landing` / `count_landing_rows` / `reset_extract_state` /
  extract row counting all share an fsspec-based helper. Adding `s3://`
  or `gs://` landing in the future is mostly a credentials-passthrough
  change in the destination-build path plus the corresponding extras in
  `pyproject.toml`; the read side is already URL-scheme agnostic.
- Doctor checks gain abfss URL recognition: when `bucket_url` is abfss,
  the credentials block must contain `azure_storage_account_name`. No
  live reachability probe is attempted — it would require credentials
  doctor cannot assume are populated outside the pipeline runtime.
