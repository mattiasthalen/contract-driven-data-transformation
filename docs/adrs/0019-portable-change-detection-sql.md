# 0019. Portable change-detection SQL via subquery `ROW_NUMBER()`

- **Status:** Accepted
- **Date:** 2026-05-08
- **Deciders:** mattiasthalen

## Context

`change_detection.load_latest_hash` ran a `QUALIFY ROW_NUMBER() OVER (...) = 1`
query. DuckDB / DuckLake / Postgres support `QUALIFY`, but SQL Server, MySQL,
and SQLite do not. Adding any of those as a destination would have forced one
of: (a) per-destination SQL branching (rejected by ADR-0016), (b) a
destination-specific read-path module, or (c) duplicate query logic gated by
dialect detection. All three are abstractions on top of dlt's own destination
abstraction, which ADR-0016 already chose against.

## Decision

`load_latest_hash` always emits the portable subquery form:

    SELECT <pk_cols>, _row_hash FROM (
      SELECT <pk_cols>, _row_hash,
             ROW_NUMBER() OVER (PARTITION BY <pk_cols> ORDER BY _dlt_load_id DESC) AS _das_rn
        FROM "<dataset>"."<table>"
    ) AS _das_latest
    WHERE _das_rn = 1

The form is supported on every relational engine das-cli verifies: DuckDB,
DuckLake (which is DuckDB), Postgres, SQL Server (2012+), MySQL (8.0+),
SQLite (3.25+). No engine-specific branching at any layer.

The window-aliased column (`_das_rn`) uses the das-cli prefix to avoid
colliding with any user column reachable through projection.

## Alternatives considered

- **Branch on dialect inside `change_detection.py`.** Rejected: contradicts
  ADR-0016, which already rejected per-destination SQL. The branch grows
  with every new destination.
- **Detect engine via `pipeline.sql_client().capabilities`.** Rejected:
  same downside as branching, plus tying das-cli to dlt internals beyond
  the contract surface ADR-0016 locked in (`pipeline.sql_client()`).
- **Keep `QUALIFY`; require destinations to support it.** Rejected: rules
  out SQL Server, MySQL, and SQLite — exactly the destinations issue #50
  is verifying.
- **Use `DISTINCT ON` (Postgres-only).** Rejected: not portable. Same
  failure mode as `QUALIFY`.

## Consequences

- One SQL string covers every relational destination das-cli supports.
- Adding a new relational destination (Snowflake, Redshift, Oracle, …) is
  a config-and-glue change, not a query-rewrite change.
- The query is one subquery deep instead of flat. Negligible cost on every
  engine tested — the window function is the dominant work either way.
- The column alias `_das_rn` enters the destination warehouse only inside
  the subquery scope; it is never selected, never written, never visible
  on the outer result.
