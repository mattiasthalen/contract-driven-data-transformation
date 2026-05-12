# das-cli

Contract-driven ingestion for the raw→staging boundary, built on [dlt](https://dlthub.com/).

[![PyPI version](https://img.shields.io/pypi/v/das-cli.svg)](https://pypi.org/project/das-cli/)
[![Python versions](https://img.shields.io/pypi/pyversions/das-cli.svg)](https://pypi.org/project/das-cli/)
[![CI](https://github.com/mattiasthalen/das-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/mattiasthalen/das-cli/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/mattiasthalen/das-cli.svg)](LICENSE)

## What it is

das-cli lands raw source data into a compressed JSONL landing zone, then
promotes it into a contract-enforced warehouse (DuckDB, DuckLake, or Delta).
ODCS v3
contracts are the single source of truth for schema, types, and keys —
schemas are *frozen and projected*, not inferred at load time.

It is scoped to the DAS layer: lossless landing and contract-projected
staging. It is *not* an ELT modeling tool. Transformations, business logic,
and downstream modeling belong in the layers above (dbt, SQLMesh, etc.).

## How it works

das-cli works in three steps — a one-time bootstrap, then two pipelines per
ingest:

1. **Bootstrap a contract** — point das-cli at an OData service or OpenAPI
   spec; it emits an editable ODCS v3 contract per resource, plus a
   `_source.yml` for connection details. (ADR-0005, ADR-0006, ADR-0015.)

2. **P1 — land** — extract raw records into a compressed JSONL landing zone
   under `./landing/`, hive-partitioned by extract date. Each row is stored
   as a `_data: json` blob — lossless, no schema applied. (ADR-0002,
   ADR-0003.)

3. **P2 — promote** — project the JSONL blobs into contract-enforced DuckDB
   staging tables. Schemas are frozen against the ODCS contract. Loads are
   append-only with row-hash change detection: each row's hash is compared
   against the latest hash per primary key in the destination, and only
   changed rows are appended. (ADR-0004, ADR-0008, ADR-0012.)

## Quickstart

```bash
uv tool install das-cli

mkdir my-data && cd my-data
das init

das source add adventureworks \
  --type odata \
  --url https://demodata.grapecity.com/adventureworks/odata/v1

das contract bootstrap adventureworks
das ingest adventureworks
```

For a SQL source (Oracle / SQL Server / Postgres / MySQL / SQLite), pass a
SQLAlchemy URL with no credentials — das-cli templates `env_var(...)` for
username / password into `_source.yml` and writes a matching `.env`
block. The driver wheel is your responsibility:

```bash
uv tool install das-cli --with oracledb       # or --with pyodbc

das source add finance \
  --type sql \
  --url "oracle+oracledb://oracle-host:1521/?service_name=XEPDB1"
# Edit .env: set FINANCE__USERNAME / FINANCE__PASSWORD.

das contract bootstrap finance
das ingest finance
```

After `das ingest`:

- raw JSONL lands in `./landing/`, hive-partitioned by extract date
- contract-enforced staging tables live in `./das.duckdb`

## Concepts

- **Contract** — an [ODCS v3](https://bitol-io.github.io/open-data-contract-standard/)
  YAML file per resource. Defines schema, types, and primary keys. Edited by
  hand after `bootstrap`; frozen on ingest. (ADR-0005, ADR-0012.)
- **`_source.yml`** — per-source connection config (type, URL, auth). Kept
  separate from contracts so resource definitions stay portable. (ADR-0005.)
- **`das.*` custom properties** — the namespace for das-cli's extensions to
  ODCS, including `das.endpoint`, `das.hash_exclude`, and load-date hints.
  (ADR-0011, ADR-0014.)
- **Landing zone** — `./landing/<source>/<resource>/_extracted_on=YYYY-MM-DD/`,
  compressed JSONL, hive-partitioned. The lossless raw record. (ADR-0002,
  ADR-0013.)
- **P1 / P2 pipelines** — extract (source → landing) and load (landing →
  DuckDB). One P1 per source, one shared P2. (ADR-0002, ADR-0008.)
- **Secrets** — referenced in `_source.yml` via `{{ env_var("...") }}`. No
  `.dlt/secrets.toml`. (ADR-0007.)

## Sources & destinations

das-cli is built on [dlt](https://dlthub.com/), so in principle any dlt
[source](https://dlthub.com/docs/dlt-ecosystem/verified-sources) or
[destination](https://dlthub.com/docs/dlt-ecosystem/destinations) should
work. The e2e suite verifies *edges*, not the full matrix: each source is
exercised against DuckDB, and each destination is exercised against
AdventureWorks (OData). A row below means the corresponding edge has an
end-to-end test against a real instance.

### Verified sources (against DuckDB)

| Source              | Notes                                                  |
|---------------------|--------------------------------------------------------|
| OData v2 / v4       | OData metadata bootstrap (ADR-0006)                    |
| OpenAPI / REST      | Per-resource `das.endpoint` (ADR-0014, 0015)           |
| Oracle (oracledb)   | SQLAlchemy reflection (ADR-0018); Oracle Free          |
| SQL Server (pyodbc) | SQLAlchemy reflection (ADR-0018); ODBC Driver 18       |

### Verified destinations (against OData / AdventureWorks)

| Destination | Notes                                                  |
|-------------|--------------------------------------------------------|
| DuckDB      | Default; in-process, no container                      |
| DuckLake    | Local DuckDB-file catalog (ADR-0016)                   |
| Delta       | Local or abfss-backed Delta (ADR-0017, ADR-0020)       |

### Cloud landing & destination (abfss / OneLake)

`landing.bucket_url` and the delta destination's `bucket_url` accept
`abfss://` URLs, with Azure auth surfaced through credentials (ADR-0020).
Service-principal mode:

```yaml
landing:
  bucket_url: "abfss://workspace@onelake.dfs.fabric.microsoft.com/lh.Lakehouse/Files/landing"
  credentials:
    azure_storage_account_name: onelake
    azure_tenant_id: "{{ env_var('AZURE_TENANT_ID') }}"
    azure_client_id: "{{ env_var('AZURE_CLIENT_ID') }}"
    azure_client_secret: "{{ env_var('AZURE_CLIENT_SECRET') }}"

target:
  destination: delta
  credentials:
    bucket_url: "abfss://workspace@onelake.dfs.fabric.microsoft.com/lh.Lakehouse/Tables"
    azure_storage_account_name: onelake
    azure_tenant_id: "{{ env_var('AZURE_TENANT_ID') }}"
    azure_client_id: "{{ env_var('AZURE_CLIENT_ID') }}"
    azure_client_secret: "{{ env_var('AZURE_CLIENT_SECRET') }}"
```

Omit the `azure_client_*`/`azure_tenant_id` keys to fall back on
`DefaultAzureCredential` (Azure CLI login, managed identity, env vars).
Pointing `target.credentials.bucket_url` at `<lakehouse>.Lakehouse/Tables`
combined with the default `dataset.prefix: das` produces the layout
`Tables/das__<source>/<table>/`, which a schema-enabled Fabric Lakehouse
reads as the schema `das__<source>`.

### Want a combination verified?

[Open an issue](https://github.com/mattiasthalen/das-cli/issues/new)
describing the source or destination you'd like to use. "Verified" means
there's an end-to-end edge test against a real instance — source verified
against DuckDB, or destination verified against OData. We don't fan out the
full N×M matrix; if you need a specific (source, destination) pair
exercised, file an issue and we'll discuss whether it warrants its own test.

## Development

```bash
uv sync
uv run pytest                       # unit + integration
uv run pytest -m e2e                # opt-in; hits public AdventureWorks/Northwind APIs
uv run pre-commit run --all-files
```

For architectural context (decision records, design specs, implementation
plans), see the **Documentation** section below and `CLAUDE.md`.

## Documentation

- [`docs/adrs/`](docs/adrs/) — Architecture Decision Records: *why is it
  built this way?*
- [`docs/superpowers/specs/`](docs/superpowers/specs/) — design specs:
  *what's planned / shipped?*
- [`docs/superpowers/plans/`](docs/superpowers/plans/) — implementation
  plans: *how is it being built?*
- [`CLAUDE.md`](CLAUDE.md) — project rules and ADR lifecycle policy:
  *what are the rules?*

## License

See [`LICENSE`](LICENSE).
