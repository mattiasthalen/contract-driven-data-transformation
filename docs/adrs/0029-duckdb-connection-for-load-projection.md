# 0029. DuckDB connection for load-time projection

- **Status:** Accepted
- **Date:** 2026-05-19
- **Deciders:** Mattias Thalén

## Context

ADR-0021 explicitly rejected "opening a separate `duckdb.connect()` bypassing
dlt" as a way to read OneLake-resident state, on the grounds that doing so
would double the read path: dlt already owns destination-specific connection
plumbing, and a second connection would need its own auth wiring.

ADR-0028 introduces a second use of DuckDB at load time — not for reading
destination-managed state, but for producing Arrow batches that flow **into**
the destination. The dlt SQL client cannot serve this need: it is destination-
agnostic at the type level (it doesn't expose `read_json` or `delta_scan`),
and even if we attached the landing files to dlt's DuckDB client we'd still
be coupling load-time projection to a client that's primarily designed for
read-back queries.

This ADR re-opens that rejected alternative for the load-time projection use
case only.

## Decision

A new helper `das_cli.dlt_glue.azure_credentials._open_duckdb_for_load(*,
bucket_url, azure)` opens an ephemeral, in-memory DuckDB connection scoped to
one resource's load. It:

1. Calls `duckdb.connect(":memory:")`.
2. Installs and loads the `azure` and `delta` extensions.
3. For Fabric URLs, acquires a fresh bearer token and issues
   `CREATE OR REPLACE SECRET …` using the existing
   `_build_fabric_secret_sql(bucket_url=..., token=...)` builder (shared with
   ADR-0021's `_install_fabric_duckdb_secret`).
4. Yields the connection; closes it on exit.

The helper is used **only** by `_build_load_resource_duckdb` (ADR-0028).
ADR-0021's `open_sql_client` continues to be the wrapper for destination-
managed reads (`change_detection.load_latest_hash` etc.) on all destinations.

## Alternatives considered

- **Attach landing files via dlt's `pipeline.sql_client()`.** The dlt
  SQL client for the filesystem destination is a DuckDB-backed in-memory
  client (ADR-0017 Decision C), so technically possible. Rejected because
  the client is shared with read-back and would couple load-time
  projection to destination-side concerns. Two single-purpose helpers are
  clearer than one dual-purpose client.
- **Reuse the load pipeline's own connection across resources.** dlt manages
  per-pipeline connection lifecycle, and a long-lived connection complicates
  token refresh. Per-resource ephemeral connections acquire a fresh token at
  open, mirroring ADR-0021's per-call posture.
- **Implement token refresh inside the load-time connection.** Out of scope
  — token TTL is ~1h, well above any single resource's load duration in
  observed workloads.

## Consequences

**Positive:**

- ADR-0028's load path has a clean, narrowly-scoped auth surface.
- Token TTL handled per-resource — no refresh logic to maintain.

**Negative:**

- das-cli now imports `duckdb` directly (eager top-level import). Previously,
  ADR-0016 stated "das-cli no longer imports `duckdb` for read access." This
  ADR narrows that to "das-cli no longer imports `duckdb` for destination-
  managed reads."

**Neutral:**

- ADR-0021's Decision E is unchanged. `open_sql_client` and
  `_install_fabric_duckdb_secret` remain the canonical surfaces for
  destination-managed reads.
- Existing duckdb / ducklake destinations are unaffected.
