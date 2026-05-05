# das-cli

Contract-driven DAS-layer ingestion CLI built on [dlt](https://dlthub.com/).

`das-cli` lands raw source data into a compressed JSONL landing zone, then
promotes it into a contract-enforced DuckDB warehouse using ODCS v3 contracts
as the single source of truth for schema, types, and keys.

## Status

v0.1 — pre-stable. See `docs/superpowers/specs/2026-05-05-das-cli-v0.1-design.md`
for the design and `docs/adrs/` for architectural decisions.

## Quickstart

```bash
uv tool install das-cli
mkdir my-data && cd my-data
das init
das source add adventureworks --type odata --url https://demodata.grapecity.com/adventureworks/odata/v1
das contract bootstrap adventureworks
das ingest adventureworks
```

Reads land into `./landing/`. The DuckDB file `das.duckdb` holds contract-enforced staging tables.

## Development

```bash
uv sync
uv run pytest          # unit + integration
uv run pytest -m e2e   # hits public AdventureWorks/Northwind APIs
uv run pre-commit run --all-files
```

## License

See `LICENSE`.
