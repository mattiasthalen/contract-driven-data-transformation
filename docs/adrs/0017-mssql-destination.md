# 0017. Add SQL Server as a verified destination

- **Status:** Accepted
- **Date:** 2026-05-08
- **Deciders:** mattiasthalen

## Context

ADR-0016 set up destination dispatch in `_build_destination` with two
verified destinations (duckdb, ducklake) and committed das-cli to reading
latest row hashes through `pipeline.sql_client()`. Users asked for SQL
Server next. Verifying it surfaced two specific issues that the existing
dispatch didn't anticipate:

1. The latest-hash query in `change_detection.load_latest_hash` uses
   `QUALIFY`. DuckDB supports it; SQL Server does not. ADR-0016 explicitly
   rejected destination-branched SQL inside `change_detection.py`, so the
   query has to become portable rather than gain a per-destination branch.
2. dlt's mssql destination accepts credentials in two shapes — a SQLAlchemy
   URL string and a structured dict (`drivername/host/port/database/...`).
   The other verified destinations both take a dict; duckdb additionally
   accepts a bare path. We need a single dispatch path that covers both
   without widening `das.yaml`'s `credentials` field to `dict | str`,
   because keeping it `dict` preserves the declarative shape every other
   destination uses.

## Decision

**Decision A: portable `ROW_NUMBER()` subquery in `load_latest_hash`.**
The `QUALIFY ROW_NUMBER() ... = 1` query is rewritten as an outer
`SELECT … FROM (SELECT …, ROW_NUMBER() OVER (...) AS _das_rn) WHERE _das_rn = 1`.
Same plan, same semantics, runs on DuckDB, SQL Server 2017+, Postgres,
BigQuery, Snowflake. No per-destination branching is introduced.

**Decision B: third branch in `_build_destination` for `mssql`.**
The branch reads `target.credentials` as a dict and treats one optional
key, `connection_string`, as an escape hatch for the URL form: when
present, its value is forwarded as `dlt.destinations.mssql(credentials=…)`;
otherwise the dict itself is forwarded for dlt's spec machinery to assemble.
`enable_dataset_name_normalization=False` is set, matching the existing
branches per ADR-0016. `das.yaml`'s `credentials: dict` shape is preserved.

**Decision C: pyodbc + Microsoft ODBC Driver 18 for SQL Server.**
This is dlt's default mssql backend. Verifying das-cli against dlt's
default keeps us aligned with dlt's own test matrix and avoids maintaining
a parallel driver story.

**Decision D: verify via `testcontainers[mssql]` in integration and e2e
tests.** A `mssql_workspace` fixture in `tests/conftest.py` spins up
`mcr.microsoft.com/mssql/server` per test session, with built-in readiness
probes and cleanup. Mirrors the existing duckdb/ducklake fixture pattern
and avoids hand-rolled docker subprocess plumbing.

## Alternatives considered

- **Branch SQL by destination inside `change_detection.py`.** Rejected:
  ADR-0016 already rejected this pattern. The portable rewrite costs
  one extra subquery level on every destination, which is what query
  optimizers expand `QUALIFY` to internally anyway.
- **Widen `das.yaml`'s `credentials` to `dict | str`.** Rejected: forces
  every existing branch to handle two input types. The `connection_string`
  key inside the dict gives the URL form a home without changing the
  schema's declarative shape.
- **Use SQLAlchemy or pymssql as the dlt mssql backend.** Rejected:
  pyodbc is dlt's default. Switching backends would mean tracking dlt's
  upstream choice separately for no UX gain.
- **Verify against Azure SQL or a hosted instance.** Rejected: not
  reproducible for contributors and adds a credential-management problem
  to CI. testcontainers gives every contributor the same target.
- **Mock the destination at the SQL-client layer.** Rejected: would
  exercise das-cli's code without exercising dlt's mssql destination,
  which is exactly the surface this ADR is verifying.

## Consequences

- Adding mssql is a one-branch change in `_build_destination` plus
  `dlt[mssql]` in `pyproject.toml`, matching ADR-0016's stated cost model.
- The `QUALIFY` rewrite touches DuckDB and DuckLake too. Behaviour is
  identical; the portable form is what those engines' planners produce
  internally for `QUALIFY`. Existing tests cover the regression surface.
- das-cli now depends transitively on pyodbc, which requires
  Microsoft ODBC Driver 18 to be installed at the OS level. README
  documents the install step; CI installs it before running mssql tests.
- testcontainers requires Docker on the test host. CI runners have it;
  contributors who skip mssql tests are unaffected (the fixture is only
  imported by mssql-tagged tests).
- Locks in dlt's mssql destination as the contract surface for SQL
  Server. A future move off dlt's mssql destination would require
  revisiting this ADR.
