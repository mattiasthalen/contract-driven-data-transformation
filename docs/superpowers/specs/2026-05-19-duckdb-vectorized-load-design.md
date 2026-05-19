# DuckDB-vectorized P2 load — design

**Date:** 2026-05-19
**Related:** ADR-0004, ADR-0012, ADR-0013, ADR-0016, ADR-0017, ADR-0020, ADR-0021, ADR-0027
**Anticipated ADRs:** new ADR superseding ADR-0016 Decision B (change-detection
read path) and revising ADR-0021's "rejected alternative" about opening a
DuckDB connection outside `pipeline.sql_client()`.

## Summary

Replace the per-row Python projection + hashing + change-detection loop in
`src/das_cli/pipelines/load.py` with a single DuckDB query that:

1. reads the JSONL landing files (gzipped or plain) directly via
   `read_json_auto`;
2. projects per the ODCS contract — physical → logical names, JSON-path
   resolution for nested fields, decimal casting;
3. computes `_row_hash` and the four `_loaded_/_extracted_` metadata
   columns;
4. anti-joins against `delta_scan('<bucket_url>/<table>')` (or the
   destination-equivalent prior table) so unchanged rows never leave the
   query;
5. streams the result as Arrow record batches to a `@dlt.resource`, which
   commits to the existing destination unchanged.

The Python row generator becomes a thin wrapper that builds the SQL from
the contract, opens a private DuckDB connection (re-using the OneLake
secret-install helper), and yields Arrow batches.

`schema_contract: freeze` continues to live in dlt — drift behaviour is
preserved exactly (see the matrix in §4). Hash compatibility forces a
one-time replay on first run after the upgrade (§4.2).

## Problem

P2's hot path on Fabric ingests today:

```
JSONL landing  ──►  iter_landing_records   (Python json.loads per line)
              ──►  _project_record         (Python dict get + dotted-path resolve per column)
              ──►  compute_row_hash        (canonical json.dumps + md5 per row)
              ──►  ChangeDetectionFilter   (dict lookup per row; latest_hash preloaded into memory)
              ──►  dlt resource yield      (one Python dict per row)
              ──►  dlt normalize           (rebuilds Arrow internally)
              ──►  Rust deltalake writer   (writes Parquet to OneLake)
```

For a 5M-row resource with a 200-column contract this is dominated by
Python-loop overhead: `json.loads`, attribute lookups, hash compute, and
dlt's own normalize step rebuilding Arrow from Python dicts. We have
observed loads where `_projected_iter` accounts for 60-80% of wall time;
the actual write to OneLake is a minority.

Two observations together motivate the rewrite:

- **DuckDB reads JSONL into Arrow vectorized** — `read_json_auto` on a
  list of gzipped files routes through DuckDB's parallel scanner. For
  the same 5M-row resource, end-to-end read + project + hash in SQL is
  empirically 20-50× faster than the Python loop.
- **dlt resources can yield Arrow tables directly** — when a resource
  yields `pyarrow.Table` (or `RecordBatch`), dlt's normalizer skips the
  per-row JSON pass and routes the Arrow into the destination's writer.
  For the Rust deltalake writer the Arrow batches are the native input.

So the optimization is the same shape as the existing pipeline, with
the per-row Python work pushed into a single DuckDB query.

### What stays unchanged

- `schema_contract: freeze` (ADR-0012) — dlt still enforces freeze on
  the Arrow yield. Type-drift detection and `columns: freeze` semantics
  are not affected by where the row factory lives.
- `write_disposition` ("append" incremental, "replace" with `--full`).
- ADR-0013's two timestamp pairs (`_extracted_/_loaded_`).
- ADR-0017's per-resource `table_format="delta"` plumbing.
- ADR-0020 / ADR-0021's auth surfaces (adlfs, deltalake, DuckDB secret).
- The dlt pipeline object, dataset naming, and the dispatch in
  `_build_destination`.

### What changes

- `_build_load_resource` no longer iterates landing line-by-line.
- `compute_row_hash` is replaced by a SQL hash function with the same
  shape but a different canonical form — see §4.2 for the migration
  consequence.
- `change_detection.load_latest_hash` is retained for the duckdb /
  ducklake destinations (Python path) but is **not** called on the
  delta path; the JOIN happens inside the new DuckDB query.
- `iter_landing_records` keeps its current behaviour for everything
  outside the P2 hot path (doctor counts, tests). Only `_build_load_resource`
  is rerouted.

## Decision

### A. Scope: delta destination only in v0.1

The new path is gated on `target.destination == "delta"`. The duckdb
and ducklake destinations stay on the existing Python loop. Rationale:

- delta is where the volume problem lives — local DuckDB is fast
  enough; ducklake is rare and its prior-state read path is more
  involved.
- `delta_scan` over a Delta table is a clean, well-supported way to
  read prior state from outside the dlt pipeline; the analogous
  attach-and-read against DuckDB/DuckLake files duplicates dlt's
  own connection plumbing for no measurable benefit.
- Bounded surface area for the first release; the Python path is the
  safe fallback for any destination we haven't ported.

`_build_load_resource` dispatches:

```python
if cfg.target.destination == "delta" and primary_key and not full:
    res = _build_load_resource_duckdb(...)
else:
    res = _build_load_resource_python(...)   # existing code, unchanged
```

`--full` stays on the Python path because the dedupe-by-PK step at
the end is easier to express in Python and `--full` is rarely the
performance-critical case.

### B. SQL generation from `LoadedContract`

A new module `src/das_cli/pipelines/duckdb_query.py` builds the SQL.

For each `OdcsProperty` in `contract.contract.primary_schema.properties`:

| ODCS shape | SQL projection |
|---|---|
| `logicalType: string`, no `das.source_path` | `CAST(_data->>'<physicalName>' AS VARCHAR) AS <name>` |
| `logicalType: integer` | `CAST(_data->>'<physicalName>' AS BIGINT) AS <name>` |
| `logicalType: number`, no `physicalType` | `CAST(_data->>'<physicalName>' AS DOUBLE) AS <name>` |
| `logicalType: number`, `physicalType: decimal(p,s)` | `CAST(_data->>'<physicalName>' AS DECIMAL(p, s)) AS <name>` |
| `logicalType: boolean` | `CAST(_data->>'<physicalName>' AS BOOLEAN) AS <name>` |
| `logicalType: date` | `CAST(_data->>'<physicalName>' AS DATE) AS <name>` |
| `logicalType: timestamp` | `CAST(_data->>'<physicalName>' AS TIMESTAMPTZ) AS <name>` |
| `logicalType: object` or `array` | `CAST(_data->'<physicalName>' AS JSON) AS <name>` |
| `das.source_path: a.b.c` | `CAST(_data->'a'->'b'->>'c' AS …) AS <name>` |

`->>` returns scalar text from JSON; `->` returns a JSON sub-tree. The
final segment of a dotted path uses `->>`, the intermediate ones use
`->`.

Strict `CAST` is used, not `TRY_CAST`. Type-drift in source data raises
inside DuckDB with a column-and-value-bearing error message; we surface
that to the user with the resource name prepended. This mirrors
ADR-0012's freeze stance — fail fast, no silent nulls.

`_dlt_load_id` is read off the JSONL line itself (P1 already injects
it):

```sql
to_timestamp(CAST(_data->>'_dlt_load_id' AS DOUBLE)) AT TIME ZONE 'UTC' AS _extracted_at,
CAST(to_timestamp(CAST(_data->>'_dlt_load_id' AS DOUBLE)) AT TIME ZONE 'UTC' AS DATE) AS _extracted_on
```

`_loaded_at` / `_loaded_on` are constant per pipeline run; they're
**not** in the SQL — the resource generator appends them as Arrow
constant columns after the DuckDB query returns (see §C).

### C. Row hash in SQL

The current Python hash:

```python
md5(json.dumps(canonical(record minus hash_exclude), separators=(',',':'), default=str, ensure_ascii=False))
```

The new SQL hash:

```sql
md5(concat_ws(
    '\x1f',
    -- one fragment per contract column NOT in das.hash_exclude
    -- (also NOT _row_hash / _extracted_/_loaded_ — those don't exist yet)
    coalesce(CAST(<col1> AS VARCHAR), '\x1e'),
    coalesce(CAST(<col2> AS VARCHAR), '\x1e'),
    ...
)) AS _row_hash
```

Two byte-level choices:

- `\x1f` (ASCII Unit Separator) as the column separator — chosen because
  it's a control char that cannot appear in normal data, removes any
  ambiguity with values containing commas/pipes.
- `\x1e` (ASCII Record Separator) as the NULL sentinel — distinguishes
  `NULL` from an empty string in any single column.

The hash is **not byte-compatible with the existing Python hash.** This
is the migration consequence in §4.2.

Two semantic shifts vs. the current Python hash, both deliberate:

1. **Hash is over projected columns, not the raw record.** Today
   `compute_row_hash(raw, exclude=hash_exclude)` includes any raw
   field, contract-declared or not. Under the new scheme, extras-not-in-contract
   are invisible to the hash (and have always been invisible to the
   destination — ADR-0012 projection). This makes the hash a function
   of what's actually persisted, which is the property users probably
   expected all along.
2. **Hash order is contract-declaration order.** Today's canonical JSON
   sorts keys; the new scheme uses the order columns appear in the
   contract. Reordering columns in the contract YAML invalidates all
   prior hashes — same as adding/removing a column. This is acceptable
   because contract column order is already meaningful for `das contract
   diff` and changing it is a deliberate edit, not drift.

`das.hash_exclude` is honoured by simply omitting those columns from
the `concat_ws` list. ADR-0004's role of `hash_exclude` is preserved.

### D. Anti-join against prior state

The full query template, for the incremental case:

```sql
WITH projected AS (
    SELECT
        -- column projections, see §B
        <col1>, <col2>, ...,
        -- metadata
        to_timestamp(CAST(_data->>'_dlt_load_id' AS DOUBLE)) AS _extracted_at,
        CAST(to_timestamp(CAST(_data->>'_dlt_load_id' AS DOUBLE)) AS DATE) AS _extracted_on,
        -- row hash, see §C
        md5(concat_ws('\x1f', ...)) AS _row_hash
    FROM read_json_auto(?, format='newline_delimited', compression='gzip')
),
projected_latest AS (
    -- collapse same-PK rows within this batch to the latest by _dlt_load_id
    SELECT * EXCLUDE (rn) FROM (
        SELECT *,
               ROW_NUMBER() OVER (
                   PARTITION BY <pk_cols>
                   ORDER BY _extracted_at DESC
               ) AS rn
        FROM projected
    )
    WHERE rn = 1
),
prior AS (
    SELECT <pk_cols>, _row_hash AS prior_hash
    FROM delta_scan(?)
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY <pk_cols>
        ORDER BY _dlt_load_id DESC
    ) = 1
)
SELECT p.*
FROM projected_latest p
LEFT JOIN prior USING (<pk_cols>)
WHERE p._row_hash IS DISTINCT FROM prior.prior_hash
```

Three subtleties:

- **`projected_latest` dedupes within the current batch.** The Python
  `ChangeDetectionFilter` does this implicitly by updating its in-memory
  `latest_hash` dict as it streams; the SQL version needs an explicit
  window function so that multiple landing-file copies of the same PK
  don't all pass the filter and produce duplicate rows in the same
  load.
- **`prior` returns an empty result when the Delta table doesn't
  exist.** `delta_scan` raises a specific exception that we catch in
  Python (see §E); when caught, we skip the JOIN entirely and pass
  `projected_latest` straight through.
- **`IS DISTINCT FROM`** handles the case where `prior.prior_hash` is
  NULL (no prior row for this PK) — those rows should pass the filter.

For the `--full` case, the wrapper bypasses the new path entirely
(see §A).

### E. Python wrapper

The new resource generator opens a private DuckDB connection, configures
auth, runs the SQL, and yields Arrow batches:

```python
def _build_load_resource_duckdb(contract, *, landing, source, resource,
                                hash_exclude, primary_key, dataset,
                                schema_contract, bucket_url, azure,
                                progress_handle) -> Any:
    cols = build_dlt_columns(contract.contract)
    table_name = contract.contract.primary_schema.physicalName or contract.resource_name
    sql, jsonl_glob, delta_url = build_query(  # see duckdb_query.py
        contract=contract,
        landing=landing,
        source=source,
        resource=resource,
        hash_exclude=hash_exclude,
        bucket_url=bucket_url,
        table_name=table_name,
    )

    @dlt.resource(name=table_name, write_disposition="append",
                  primary_key=primary_key, columns=cols,
                  schema_contract=schema_contract, table_format="delta")
    def _gen() -> Iterator[pa.RecordBatch]:
        pkg = dlt.current.load_package_state()
        loaded_at = datetime.fromtimestamp(float(pkg["load_id"]), tz=UTC)
        loaded_on = loaded_at.date()

        with _open_duckdb_for_load(bucket_url=bucket_url, azure=azure) as conn:
            try:
                reader = conn.execute(sql, [jsonl_glob, delta_url]).fetch_record_batch(
                    rows_per_batch=64_000
                )
            except duckdb.IOException as e:
                if _is_table_not_found(e):
                    reader = _projected_only(conn, sql_first_cte_only, [jsonl_glob])
                else:
                    raise

            for batch in reader:
                batch = _append_constant_columns(batch, _loaded_at=loaded_at,
                                                 _loaded_on=loaded_on)
                if progress_handle is not None:
                    progress_handle.advance(table_name, batch.num_rows)
                yield batch

    return _gen
```

Key points:

- `_open_duckdb_for_load(bucket_url, azure)` is a new helper in
  `dlt_glue/azure_credentials.py` that opens a plain `duckdb.connect()`,
  loads the `azure` and `delta` extensions, and — for Fabric URLs —
  installs the same `PROVIDER ACCESS_TOKEN` secret as
  `_install_fabric_duckdb_secret`. The existing SQL string builder
  (`_build_fabric_secret_sql`) is reused unchanged.
- Two parameter binds: the JSONL glob and the Delta table URL. No
  string interpolation of either into the SQL.
- First-load case: catch `delta_scan`'s "table not found" exception
  and re-run with the `WITH projected_latest AS (...) SELECT * FROM
  projected_latest` shape (no JOIN). Implementation detail: we generate
  the two SQL variants up-front and choose at execution time rather
  than catching mid-stream.
- Arrow batches are yielded from the DuckDB record-batch reader at
  `rows_per_batch=64_000` (DuckDB default; tunable later if memory
  becomes an issue).
- `_append_constant_columns` attaches `_loaded_at` and `_loaded_on` as
  Arrow constant columns to each batch — keeps these out of SQL where
  they'd require a parameter on every row.
- Progress is advanced once per batch, not once per row. Existing
  `ProgressHandle.wrap` becomes `ProgressHandle.advance(name, n)`; the
  wrapping API stays for the Python path.

### F. Auth helper refactor

ADR-0021 currently rejects "opening a separate `duckdb.connect()`
bypassing dlt" on the grounds of doubling the read path. The new
design re-introduces a separate connection — but for write-time
processing, not the destination-agnostic read path that ADR-0021
defended. The split:

- `change_detection.load_latest_hash` (duckdb/ducklake destinations,
  Python path) — unchanged, still goes through
  `pipeline.sql_client()` + `open_sql_client`. ADR-0016 / ADR-0021
  preserved.
- New `_open_duckdb_for_load` (delta destination, vectorized path) —
  a separate, ephemeral DuckDB connection scoped to one resource's
  load. Used only for Arrow production, never for queries
  against the dlt-managed destination state outside the load.

The new helper imports `duckdb` directly. ADR-0016's "das-cli no
longer imports `duckdb` for read access" claim is narrowed by the
new ADR: das-cli imports `duckdb` for **load-time projection**, but
**not** for destination-managed reads (those still go through
`pipeline.sql_client()`).

Token-refresh remains out of scope (token TTL ~1h, same constraint as
ADR-0020 surface 2 and ADR-0021 surface 3). Per-resource connections
acquire a fresh token at open, so a load that processes many resources
inside the same `pipeline.run` call gets a fresh token per resource.

## 3. Alternatives considered

- **B1: DuckDB for projection only, Python for change-detection.**
  Keeps `ChangeDetectionFilter` and `load_latest_hash` exactly as they
  are. Performance gain is real but smaller — the latest-hash dict
  build still iterates Python rows. Rejected because the second hop
  is cheap to push into SQL and saves the round-trip of Arrow → Python
  → Arrow.
- **Keep the row-hash byte-compatible with the Python implementation.**
  Would require either porting Python's canonical-JSON + md5 to a
  DuckDB UDF, or computing the hash in Python after the projection
  (defeating most of the optimisation). Rejected — a one-time replay
  is cheap relative to the long-term gain.
- **Read JSONL with Python, project + hash in DuckDB via in-memory
  Arrow.** Pulls JSON parsing into Python (the most expensive step) and
  ships parsed rows into DuckDB. Strictly slower than handing DuckDB
  the gzipped files directly.
- **Use the dlt `arrow` resource pattern with a pyarrow JSON reader.**
  pyarrow's JSON reader is fast but doesn't support nested-path
  extraction or per-cell type coercion the way DuckDB does. We'd end
  up reimplementing `_project_record` in Python over Arrow columns.
- **Generalise to duckdb / ducklake destinations in v0.1.** Doable;
  attaching the duckdb destination file to an external connection is
  possible (or even just opening it read-only since dlt closes it
  between runs). Deferred to a follow-up — local DuckDB is fast enough
  that the speedup wouldn't justify the extra branching.
- **Make the hash a stable function of contract column order and
  values, and persist the algorithm version in a column.** Lets us
  evolve the hash later without forcing a replay. Deferred — adds a
  column to every destination row for hypothetical future flexibility.
  If we change the hash again, that's another one-time replay; the
  cost amortises over the years between such changes.

## 4. Consequences

### 4.1 Schema-drift matrix (drift behaviour preserved)

| Scenario | Today | Under new path |
|---|---|---|
| Source JSON has extra field | Dropped by `_project_record` | Dropped by `SELECT` clause |
| Source omits expected field | `None` → dlt nullable check | `NULL` → dlt nullable check |
| Source value type mismatch | dlt's `data_type: freeze` raises | DuckDB `CAST` raises (column-named error) |
| Contract adds a column | Hashes change → all rows reload | Same |
| Contract removes a column | dlt's `columns: freeze` may raise | Same |
| Decimal precision overflow | ADR-0027 fallback + dlt enforces | `CAST … AS DECIMAL(38,9)` raises on true overflow |
| First load — no prior table | `DatabaseUndefinedRelation` caught | `delta_scan` table-not-found caught |
| Prior Delta has extra columns | Hash-only comparison ignores them | Same — we only SELECT `(pk, _row_hash)` from `delta_scan` |
| Prior Delta has fewer columns | Hash-only comparison still works | Same |

### 4.2 One-time replay on first run after the upgrade

The row-hash algorithm changes. On the first incremental run after
the upgrade, every PK's prior hash will differ from the new computed
hash, so **every row in landing is re-appended once** — exactly as if
the user had added a column to every contract on the same day.

The destination state is correct after one cycle: subsequent runs
return to no-op behaviour. The cost is one extra append-cycle of the
full landing payload. For a 10M-row resource this is the same I/O the
user already pays for an `--full` reload (which they do periodically
anyway).

The release notes need to call this out. A `das doctor` warning at
upgrade-time is feasible but adds state that v0.1 doesn't have a
clean home for — we'll document and skip the runtime detection.

### 4.3 Memory profile

- `read_json_auto` over gzip JSONL is streaming; DuckDB does not
  materialise the whole landing before the next step.
- `projected_latest`'s window function is keyed on PK + ordered by
  `_extracted_at` and is also streamed across multiple files of the
  same resource, but at peak it holds one frame per PK partition in
  memory. For very-high-cardinality PKs this is bounded by distinct
  PK count — same shape as the current Python `latest_hash` dict.
- The `LEFT JOIN` is over `prior` (PK + 32-char hex hash per PK).
  Same bound.
- Arrow batches of 64K rows × 200 columns ≈ ~100 MB peak under
  typical column widths. Well within Fabric container memory budgets.

### 4.4 Surfaces this design touches

- `src/das_cli/pipelines/load.py` — dispatch + new `_build_load_resource_duckdb`.
- `src/das_cli/pipelines/duckdb_query.py` — **new**. SQL generation
  from `LoadedContract`. Pure functions, unit-testable.
- `src/das_cli/dlt_glue/azure_credentials.py` — extract
  `_install_fabric_duckdb_secret`'s SQL build to a connection-agnostic
  function; add `_open_duckdb_for_load`.
- `src/das_cli/progress.py` — add `ProgressHandle.advance(name, n)`
  alongside the existing per-iterator wrap.
- `docs/adrs/` — new ADR superseding ADR-0016 Decision B's strict
  reading and reopening the ADR-0021 alternative.

### 4.5 Surfaces unchanged

- `src/das_cli/contracts/*` — no schema changes.
- `src/das_cli/pipelines/extract.py` — P1 is untouched.
- `src/das_cli/dlt_glue/schema_factory.py` — column hints are the
  same; ADR-0027's `decimal(38,9)` fallback flows through.
- `src/das_cli/pipelines/change_detection.py` — kept for duckdb /
  ducklake.
- All e2e tests under `tests/e2e/destinations/` — same dlt destination
  surface, same hashes after the first cycle.

## 5. Testing

### 5.1 Unit (no network, no DuckDB)

- `duckdb_query.build_query(contract)` against fixture contracts:
  - simple string/int/bool columns
  - `das.source_path: a.b.c` nested-path resolution
  - decimal with explicit precision/scale
  - decimal with the ADR-0027 `(38, 9)` fallback
  - `das.hash_exclude` omitting specific columns
  - composite primary keys
  - first-load variant (no JOIN) and incremental variant
- Asserts on exact SQL string for one canonical contract;
  property-style asserts (round-trip column count, hash-column
  presence) for the rest.

### 5.2 Integration (local DuckDB, no Fabric)

- Run the new path against a synthetic JSONL landing + an empty
  destination directory. Verify:
  - row count matches the input
  - column types match the contract
  - subsequent run with the same landing is a no-op (`projected_latest`
    LEFT JOIN `prior` is empty)
  - subsequent run with one mutated row produces exactly one new
    output row
- Hash-replay test: ingest under the Python path, then ingest under
  the DuckDB path against the same destination, then ingest a third
  time — first two diverge, third is the no-op.

### 5.3 End-to-end (gated, Fabric)

- Existing `tests/e2e/destinations/test_delta_azure.py` is re-pointed
  at the new dispatch. Expect:
  - first ingest: same end state, possibly faster wall time
  - second ingest: same no-op behaviour
- A new test case: 1M-row synthetic resource, asserts wall time
  improvement is at least 5× on the CI runner relative to a recorded
  baseline. Loose threshold to avoid flakiness; real numbers go in
  the release notes.

### 5.4 Drift fixtures (regression)

The existing freeze tests (`test_freeze_rejects_changed_type`) move
to a parametrized form: same source data, same contract drift, both
dispatch paths. Both must raise.

## 6. Roll-out

- Feature flag: none. The dispatch is hard-wired to the delta
  destination. Users on duckdb / ducklake see no behaviour change.
- Release notes call out the one-time replay (§4.2) and the
  expected speedup.
- The two new ADRs (load-path + duckdb-connection-for-load) are
  authored as part of the same PR.
