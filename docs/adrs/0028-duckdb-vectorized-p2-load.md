# 0028. DuckDB-vectorized P2 load for the Delta destination

- **Status:** Accepted
- **Date:** 2026-05-19
- **Deciders:** Mattias Thalén

## Context

P2's hot path on Fabric ingests through a per-row Python loop:
`iter_landing_records` → `_project_record` → `compute_row_hash` →
`ChangeDetectionFilter` → dlt resource yield → dlt normalize → Rust deltalake
writer. For 5M-row, 200-column resources we observed 60-80% of wall time
spent in `_projected_iter`. The actual write to OneLake is a minority cost.

Two observations motivate a rewrite: DuckDB reads JSONL into Arrow with
parallel scanners (20-50× faster than the Python loop on representative
workloads); and dlt resources can yield `pyarrow.RecordBatch` directly,
bypassing the per-row normalize step.

ADR-0016 Decision B locked change-detection reads to `pipeline.sql_client()`.
This new load-time path side-steps dlt's client because the read is against
the underlying Delta files (`delta_scan`), not against the destination state
that dlt manages. ADR-0016 Decision B is narrowed accordingly — see
Consequences.

## Decision

For the `delta` destination, when `primary_key` is set and the load is not
`--full`, route the resource builder through a new
`_build_load_resource_duckdb` that:

1. Reads landing JSONL via `read_json(?, format='newline_delimited',
   compression='gzip', columns={'_data': 'JSON', '_dlt_load_id': 'VARCHAR',
   '_dlt_id': 'VARCHAR'})`. Explicit columns (not `read_json_auto`) keep the
   inferred schema stable across files and let the `_data->>'col'` arrow
   operator work.
2. Projects per ODCS contract using `_data->>'physicalName'` (or nested
   `_data->'a'->'b'->>'c'` for `das.source_path`), with strict `CAST` per
   `logicalType` / `physicalType`. ADR-0027's `decimal(38,9)` fallback
   flows through unchanged.
3. Computes `_row_hash = md5(concat_ws(chr(31), coalesce(CAST(col AS VARCHAR),
   chr(30)), ...))` over contract-declared columns minus `das.hash_exclude`.
   ASCII Unit Separator (chr(31)) joins columns; Record Separator (chr(30))
   represents NULL.
4. Deduplicates within the current landing batch via
   `ROW_NUMBER() OVER (PARTITION BY <pk> ORDER BY _extracted_at DESC)`.
5. Reads prior state via `delta_scan('<bucket_url>/<dataset>/<table>')`,
   ordered by `_extracted_at DESC, _dlt_load_id DESC` (the secondary key
   breaks ties during the one-time replay where Python-written and DuckDB-
   written rows share `_extracted_at`).
6. Anti-joins via `LEFT JOIN ... USING (<pk>) WHERE _row_hash IS DISTINCT
   FROM prior_hash`. On first load (Delta table absent), a pre-built no-
   anti-join SQL variant is used after catching DuckDB's table-not-found
   IOException.
7. Streams `pyarrow.RecordBatch` to a `@dlt.resource(name=…,
   write_disposition="append", table_format="delta", ...)`.
8. Appends `_loaded_at` / `_loaded_on` as Arrow constant columns per batch,
   and `_dlt_load_id` / `_dlt_id` as per-load and per-row columns
   respectively (dlt's own per-row normalize step is skipped on Arrow
   resources — see Consequences).

The duckdb and ducklake destinations and the `--full` reload path stay on
the existing Python loop (`_build_load_resource_python`). They are unchanged.

## Alternatives considered

- **DuckDB for projection only, Python for change-detection.** Keeps
  `ChangeDetectionFilter` / `load_latest_hash` intact but loses the
  Arrow → Python → Arrow round-trip savings. Rejected.
- **Preserve byte-compatible row hash via a DuckDB UDF (md5 of canonical
  JSON).** Adds Python-callback overhead to the hot path. Rejected — a
  one-time replay (see Consequences) is cheap compared to the long-term win.
- **Read JSONL in Python, pass Arrow into DuckDB.** Pulls JSON parsing into
  Python, the most expensive step. Strictly slower than letting DuckDB read
  the gzipped files directly.
- **Enable `normalize.parquet_normalizer.add_dlt_id=True` to let dlt mint
  `_dlt_id` server-side.** Functionally correct but triggers a per-batch
  parquet rewrite during normalize, defeating the vectorized path's
  performance goal. We call `dlt.common.normalizers.utils.generate_dlt_ids`
  in the resource generator instead, matching dlt's encoding (10-byte
  base64) without the rewrite cost.
- **Generalise to duckdb / ducklake destinations in v0.1.** Doable; deferred
  because local DuckDB is already fast enough that the speedup wouldn't
  justify the additional branching.
- **Persist a hash-algorithm version column.** Lets us evolve the hash later
  without a replay. Deferred — adds a column to every row for hypothetical
  future flexibility.

## Consequences

**Positive:**

- 20-50× speedup on representative 5M-row Delta loads.
- Strict `CAST` per column makes drift detection column-and-value-bearing.

**Negative:**

- Row-hash bytes change (canonical-JSON-md5 → SQL-side
  `md5(concat_ws(chr(31), …))`). **On the first incremental `das load
  <source>` after upgrading, every primary key's latest row is re-appended
  once on the `delta` destination** — behaviourally identical to adding a
  column to every contract on the same day. Subsequent loads return to
  no-op behaviour. For a 10M-row resource the I/O cost is roughly one
  `--full` reload (which most operators run periodically anyway). The
  `duckdb` and `ducklake` destinations are unaffected — they stay on the
  Python path and the original hash algorithm. To trigger the replay
  deliberately at a known time, run an incremental `das load <source>`
  against the upgraded build. ADR-0026 release notes are auto-generated
  from PR titles; the upgrading PR's title carries the `feat(load):`
  prefix and operators are pointed back to this ADR from the release body.
- The DuckDB path depends on three dlt-internal surfaces:
  - `dlt.common.normalizers.naming.snake_case.NamingConvention` — used to
    map on-disk snake_case PK names (e.g. `product_id`) back to contract
    case (`ProductId`) inside the `prior` CTE, so `LEFT JOIN USING (...)`
    resolves. A dlt upgrade changing the naming module path or convention
    rules would silently break the anti-join.
  - `dlt.common.normalizers.utils.generate_dlt_ids` — used to mint
    `_dlt_id` values that match dlt's own encoding.
  - Arrow resources skip dlt's per-row normalizer entirely, so
    `_dlt_load_id` and `_dlt_id` must be projected manually. If dlt later
    changes the schema dlt's filesystem destination expects for Delta,
    the projection list will need adjusting.
- Two divergent code paths to maintain (Python and DuckDB) until the
  duckdb/ducklake destinations are also ported.

**Neutral:**

- ADR-0016 Decision B is narrowed: change-detection reads through
  `pipeline.sql_client()` still apply to the duckdb/ducklake destinations.
  The Delta destination's change-detection moves inside the load query and
  reads via `delta_scan` from an ephemeral connection (see ADR-0029).
- ADR-0017 is unchanged. ADR-0027's decimal fallback flows through unchanged.
- `schema_contract: freeze` (ADR-0012) is unaffected — dlt still enforces on
  the Arrow yield. Type-drift is now surfaced as a DuckDB ConversionException
  inside the load query rather than a dlt SchemaFrozenException, with a
  different non-zero exit code. Both paths reject drift.
