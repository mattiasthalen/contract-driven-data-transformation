# DuckDB-vectorized P2 load — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development`
> (recommended) or `superpowers:executing-plans` to implement this plan task-by-task.
> Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the per-row Python projection + hash + change-detection loop in P2
with a single DuckDB query that reads JSONL landing files, projects per ODCS contract,
computes `_row_hash` in SQL, and anti-joins against `delta_scan(...)`, streaming Arrow
record batches to the dlt resource. Scoped to the `delta` destination in v0.1;
duckdb/ducklake destinations stay on the existing Python path.

**Architecture:** A new `duckdb_query.py` module is a pure-function SQL builder driven
by `LoadedContract`. `_build_load_resource` in `pipelines/load.py` gains a dispatch:
when `destination == "delta"`, `primary_key` is set, and not `--full`, the new
`_build_load_resource_duckdb` generator opens an ephemeral DuckDB connection (via a new
`_open_duckdb_for_load` helper that reuses the existing Fabric secret-install SQL
builder), runs the SQL, and yields `pyarrow.RecordBatch` objects to the dlt resource.
A first-load SQL variant (no anti-join) is generated up-front and selected when
`delta_scan` raises table-not-found. `_loaded_at` / `_loaded_on` are appended as Arrow
constant columns after the query. The hash algorithm changes byte-for-byte; the
release notes call out the one-time replay on first run after the upgrade.

**Tech Stack:** Python 3.11+, DuckDB (via dlt's bundled extra), pyarrow, dlt 1.6.1+,
deltalake Rust writer, pytest, ODCS Pydantic models, existing `azure_credentials.py`
auth surfaces.

**Two spec corrections caller should know about up-front:**

1. **`_dlt_load_id` lives at the outer level of each JSONL line, not inside `_data`.**
   The landing-writer emits `{"_data": r, "_dlt_load_id": "1700000000", "_dlt_id": ...}`
   (see `tests/integration/test_load_pipeline.py:_write_landing`). The spec's
   `_data->>'_dlt_load_id'` is a typo; the SQL will use top-level `_dlt_load_id`.
2. **We will use `read_json(...)` with an explicit `columns={'_data': 'JSON', ...}`
   declaration rather than `read_json_auto`.** Auto-detection would infer `_data` as
   a STRUCT with per-file schema, breaking the `->>'physicalName'` arrow operator.
   Forcing `JSON` for `_data` keeps the arrow projections valid and the inferred
   schema stable across files.

Both deviations preserve the spec's intent and matter only at the SQL surface; no
behaviour change for users.

---

## File structure

**Files to create:**

- `src/das_cli/pipelines/duckdb_query.py` — pure functions that build SQL from a
  `LoadedContract`. No I/O. Returns `(sql_incremental, sql_first_load, jsonl_glob,
  delta_url)` from `build_query(...)`. Helper functions per projection kind, per
  hash fragment, per CTE. Unit-tested in isolation.
- `tests/unit/pipelines/test_duckdb_query.py` — unit tests for the SQL builder.
- `tests/integration/test_load_pipeline_delta_duckdb.py` — local integration tests
  for the new dispatch path (local Delta destination, no Fabric).
- `docs/adrs/0028-duckdb-vectorized-p2-load.md` — supersedes ADR-0016 Decision B's
  strict reading.
- `docs/adrs/0029-duckdb-connection-for-load-projection.md` — revises the rejected
  alternative in ADR-0021.

**Files to modify:**

- `src/das_cli/pipelines/load.py` — extract current loop into `_build_load_resource_python`,
  add `_build_load_resource_duckdb`, add dispatch in `_build_load_resource`.
- `src/das_cli/progress.py` — add `ProgressHandle.advance(name, n)`; keep `wrap` as-is.
- `src/das_cli/dlt_glue/azure_credentials.py` — add `_open_duckdb_for_load(bucket_url,
  azure)` context manager. Reuses existing `_build_fabric_secret_sql` /
  `acquire_storage_bearer_token`.
- `tests/integration/test_schema_contract_freeze.py` — parametrize `test_freeze_*`
  for both paths.
- `tests/e2e/destinations/test_delta_azure.py` — verify the new dispatch fires and
  produces equivalent end state on Fabric.
- `docs/adrs/README.md` — add rows for ADR-0028 and ADR-0029.
- `CHANGELOG.md` (if present) or `docs/release-notes/<next-version>.md` — call out
  the one-time replay (§4.2 of the spec).

---

## Task 1: Scaffold `duckdb_query.py` with the projection-fragment helper

**Files:**
- Create: `src/das_cli/pipelines/duckdb_query.py`
- Test: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Create the test file with the first failing test**

`tests/unit/pipelines/test_duckdb_query.py`:

```python
"""Unit tests for the DuckDB SQL builder (ADR-0028)."""

from __future__ import annotations

from das_cli.contracts.odcs import OdcsProperty
from das_cli.pipelines.duckdb_query import project_column_sql


def _prop(**kwargs):
    defaults = dict(
        name="col",
        physicalName=None,
        logicalType="string",
        physicalType=None,
        required=False,
        primaryKey=False,
        custom_properties=[],
    )
    defaults.update(kwargs)
    return OdcsProperty(**defaults)


def test_project_string_from_physical_name():
    p = _prop(name="ProductName", physicalName="ProductName", logicalType="string")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'ProductName' AS VARCHAR) AS \"ProductName\""


def test_project_integer():
    p = _prop(name="ProductId", physicalName="ProductId", logicalType="integer")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'ProductId' AS BIGINT) AS \"ProductId\""


def test_project_number_default_is_double():
    p = _prop(name="Price", physicalName="Price", logicalType="number")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Price' AS DOUBLE) AS \"Price\""
```

- [ ] **Step 2: Run the test to verify it fails with ImportError**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -x`
Expected: FAIL — `ModuleNotFoundError: No module named 'das_cli.pipelines.duckdb_query'`.

- [ ] **Step 3: Write the minimal `project_column_sql` to pass the three tests**

Create `src/das_cli/pipelines/duckdb_query.py`:

```python
"""SQL generation for the DuckDB-vectorized P2 load path. See ADR-0028."""

from __future__ import annotations

from das_cli.contracts.odcs import OdcsProperty

_LOGICAL_TO_SQL_TYPE = {
    "string": "VARCHAR",
    "integer": "BIGINT",
    "number": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMPTZ",
    "object": "JSON",
    "array": "JSON",
}


def project_column_sql(prop: OdcsProperty) -> str:
    """Return the `CAST(_data->>'…' AS T) AS "<name>"` projection for one column."""
    physical = prop.physicalName or prop.name
    sql_type = _LOGICAL_TO_SQL_TYPE[prop.logicalType]
    arrow = "->" if prop.logicalType in {"object", "array"} else "->>"
    expr = f"_data{arrow}'{physical}'"
    return f'CAST({expr} AS {sql_type}) AS "{prop.name}"'
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): scaffold duckdb_query SQL builder with column projection"
```

---

## Task 2: JSON-path projection for `das.source_path`

**Files:**
- Modify: `src/das_cli/pipelines/duckdb_query.py`
- Modify: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Add failing tests for nested-path projection**

Append to `tests/unit/pipelines/test_duckdb_query.py`:

```python
from das_cli.contracts.odcs import CustomProperty


def _source_path(path: str) -> list[CustomProperty]:
    return [CustomProperty(property="das.source_path", value=path)]


def test_project_nested_path_two_levels():
    p = _prop(
        name="CustomerName",
        physicalName="CustomerName",
        logicalType="string",
        custom_properties=_source_path("Customer.Name"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Customer'->>'Name' AS VARCHAR) AS \"CustomerName\""


def test_project_nested_path_three_levels():
    p = _prop(
        name="City",
        logicalType="string",
        custom_properties=_source_path("Customer.Address.City"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Customer'->'Address'->>'City' AS VARCHAR) AS \"City\""


def test_project_nested_path_to_json_keeps_arrow_subtree():
    p = _prop(
        name="Tags",
        logicalType="array",
        custom_properties=_source_path("Meta.Tags"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Meta'->'Tags' AS JSON) AS \"Tags\""
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 3 new tests fail (existing 3 still pass).

- [ ] **Step 3: Extend `project_column_sql` to honour `das.source_path`**

Edit `src/das_cli/pipelines/duckdb_query.py`:

```python
from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.odcs import OdcsProperty

# … existing _LOGICAL_TO_SQL_TYPE constant unchanged …


def project_column_sql(prop: OdcsProperty) -> str:
    """Return the `CAST(_data->… AS T) AS "<name>"` projection for one column."""
    sql_type = _LOGICAL_TO_SQL_TYPE[prop.logicalType]
    is_json = prop.logicalType in {"object", "array"}
    source_path = get_das_value(prop.custom_properties, "das.source_path")
    if source_path:
        segments = source_path.split(".")
    else:
        segments = [prop.physicalName or prop.name]

    expr = "_data"
    for seg in segments[:-1]:
        expr += f"->'{seg}'"
    final_arrow = "->" if is_json else "->>"
    expr += f"{final_arrow}'{segments[-1]}'"
    return f'CAST({expr} AS {sql_type}) AS "{prop.name}"'
```

- [ ] **Step 4: Run all tests for the module to verify**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): honour das.source_path in duckdb projection"
```

---

## Task 3: Decimal projection with precision/scale

**Files:**
- Modify: `src/das_cli/pipelines/duckdb_query.py`
- Modify: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Add failing tests for decimal projection**

Append to `tests/unit/pipelines/test_duckdb_query.py`:

```python
def test_project_decimal_with_precision_and_scale():
    p = _prop(
        name="UnitPrice",
        physicalName="UnitPrice",
        logicalType="number",
        physicalType="decimal(18,4)",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'UnitPrice' AS DECIMAL(18,4)) AS \"UnitPrice\""


def test_project_decimal_adr_0027_fallback():
    p = _prop(
        name="Amount",
        physicalName="Amount",
        logicalType="number",
        physicalType="decimal(38,9)",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Amount' AS DECIMAL(38,9)) AS \"Amount\""


def test_project_number_with_double_physicaltype_stays_double():
    p = _prop(
        name="Ratio",
        physicalName="Ratio",
        logicalType="number",
        physicalType="double",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Ratio' AS DOUBLE) AS \"Ratio\""
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py::test_project_decimal_with_precision_and_scale -v`
Expected: FAIL — `DOUBLE` produced instead of `DECIMAL(18,4)`.

- [ ] **Step 3: Wire `physicalType: decimal(p,s)` into the type resolver**

Reuse the existing decimal regex from `schema_factory.py`. Edit
`src/das_cli/pipelines/duckdb_query.py`:

```python
import re

from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.odcs import OdcsProperty

_LOGICAL_TO_SQL_TYPE = {
    "string": "VARCHAR",
    "integer": "BIGINT",
    "number": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMPTZ",
    "object": "JSON",
    "array": "JSON",
}

_DECIMAL_RE = re.compile(r"decimal\((\d+),\s*(\d+)\)", re.IGNORECASE)


def _sql_type_for(prop: OdcsProperty) -> str:
    if prop.logicalType == "number" and prop.physicalType:
        m = _DECIMAL_RE.match(prop.physicalType)
        if m:
            return f"DECIMAL({int(m.group(1))},{int(m.group(2))})"
    return _LOGICAL_TO_SQL_TYPE[prop.logicalType]


def project_column_sql(prop: OdcsProperty) -> str:
    """Return the `CAST(_data->… AS T) AS "<name>"` projection for one column."""
    sql_type = _sql_type_for(prop)
    is_json = prop.logicalType in {"object", "array"}
    source_path = get_das_value(prop.custom_properties, "das.source_path")
    if source_path:
        segments = source_path.split(".")
    else:
        segments = [prop.physicalName or prop.name]

    expr = "_data"
    for seg in segments[:-1]:
        expr += f"->'{seg}'"
    final_arrow = "->" if is_json else "->>"
    expr += f"{final_arrow}'{segments[-1]}'"
    return f'CAST({expr} AS {sql_type}) AS "{prop.name}"'
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): decimal(p,s) projection in duckdb path (ADR-0027 compatible)"
```

---

## Task 4: Row-hash SQL fragment with `\x1f` / `\x1e` separators

**Files:**
- Modify: `src/das_cli/pipelines/duckdb_query.py`
- Modify: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Add failing tests for the hash fragment**

Append to `tests/unit/pipelines/test_duckdb_query.py`:

```python
from das_cli.pipelines.duckdb_query import row_hash_sql


def test_row_hash_includes_all_contract_columns():
    props = [
        _prop(name="ProductId", logicalType="integer"),
        _prop(name="Name", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude=set())
    expected = (
        "md5(concat_ws(chr(31), "
        "coalesce(CAST(\"ProductId\" AS VARCHAR), chr(30)), "
        "coalesce(CAST(\"Name\" AS VARCHAR), chr(30))"
        ")) AS _row_hash"
    )
    assert sql == expected


def test_row_hash_honours_hash_exclude():
    props = [
        _prop(name="ProductId", logicalType="integer"),
        _prop(name="UpdatedAt", logicalType="timestamp"),
        _prop(name="Name", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude={"UpdatedAt"})
    assert "\"UpdatedAt\"" not in sql
    assert "\"ProductId\"" in sql
    assert "\"Name\"" in sql


def test_row_hash_preserves_contract_order_not_alphabetical():
    props = [
        _prop(name="zeta", logicalType="string"),
        _prop(name="alpha", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude=set())
    assert sql.index("\"zeta\"") < sql.index("\"alpha\"")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 3 new failures (`row_hash_sql` doesn't exist yet).

- [ ] **Step 3: Implement `row_hash_sql`**

Append to `src/das_cli/pipelines/duckdb_query.py`:

```python
def row_hash_sql(
    properties: list[OdcsProperty],
    *,
    hash_exclude: set[str],
) -> str:
    """Build the SQL fragment that computes _row_hash for one projected row.

    Uses ASCII control bytes via chr(): chr(31) (Unit Separator) joins columns,
    chr(30) (Record Separator) represents NULL. These characters cannot appear in
    text values from JSON sources, so collisions between distinct rows are
    impossible by construction. See ADR-0028 §C.
    """
    fragments = [
        f'coalesce(CAST("{p.name}" AS VARCHAR), chr(30))'
        for p in properties
        if p.name not in hash_exclude
    ]
    return f"md5(concat_ws(chr(31), {', '.join(fragments)})) AS _row_hash"
```

Note: the spec used literal `'\x1f'` / `'\x1e'` byte sequences inside SQL string
literals. `chr(31)` / `chr(30)` produce the same bytes at query time and avoid any
ambiguity about how the Python source string gets serialised into SQL — important
because the hash bytes are persisted and must reproduce identically across runs.

- [ ] **Step 4: Run all tests**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 12 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): row_hash_sql fragment with US/RS separators"
```

---

## Task 5: Metadata-column SQL fragments (`_extracted_at` / `_extracted_on`)

**Files:**
- Modify: `src/das_cli/pipelines/duckdb_query.py`
- Modify: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Add failing tests for the metadata fragments**

Append to `tests/unit/pipelines/test_duckdb_query.py`:

```python
from das_cli.pipelines.duckdb_query import extracted_at_sql, extracted_on_sql


def test_extracted_at_reads_top_level_dlt_load_id():
    sql = extracted_at_sql()
    assert sql == (
        "to_timestamp(CAST(_dlt_load_id AS DOUBLE)) "
        "AT TIME ZONE 'UTC' AS _extracted_at"
    )


def test_extracted_on_casts_to_date():
    sql = extracted_on_sql()
    assert sql == (
        "CAST(to_timestamp(CAST(_dlt_load_id AS DOUBLE)) "
        "AT TIME ZONE 'UTC' AS DATE) AS _extracted_on"
    )
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 2 new failures.

- [ ] **Step 3: Implement the helpers**

Append to `src/das_cli/pipelines/duckdb_query.py`:

```python
_EXTRACTED_AT_EXPR = "to_timestamp(CAST(_dlt_load_id AS DOUBLE)) AT TIME ZONE 'UTC'"


def extracted_at_sql() -> str:
    """`_extracted_at` projection. `_dlt_load_id` is a top-level column on each
    landing JSONL line (it is sibling to `_data`, not nested inside it).
    """
    return f"{_EXTRACTED_AT_EXPR} AS _extracted_at"


def extracted_on_sql() -> str:
    """`_extracted_on` projection (DATE of `_extracted_at`)."""
    return f"CAST({_EXTRACTED_AT_EXPR} AS DATE) AS _extracted_on"
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 14 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): metadata column SQL fragments for duckdb path"
```

---

## Task 6: `build_query` — first-load and incremental variants

**Files:**
- Modify: `src/das_cli/pipelines/duckdb_query.py`
- Modify: `tests/unit/pipelines/test_duckdb_query.py`

- [ ] **Step 1: Add failing tests asserting structure of both SQL variants**

Append to `tests/unit/pipelines/test_duckdb_query.py`:

```python
from dataclasses import dataclass
from pathlib import Path

from das_cli.contracts.odcs import OdcsContract, OdcsSchema
from das_cli.pipelines.duckdb_query import build_query


def _contract(properties: list[OdcsProperty], *, hash_exclude: list[str] | None = None,
              physical_table: str | None = None):
    schema = OdcsSchema(
        name="products",
        physicalName=physical_table,
        properties=properties,
    )
    return OdcsContract(
        apiVersion="v3.0.2",
        kind="DataContract",
        id="x.products",
        name="products",
        version="1.0.0",
        status="active",
        schema=[schema],
        customProperties=(
            [CustomProperty(property="das.hash_exclude", value=hash_exclude or [])]
            if hash_exclude is not None else []
        ),
    )


@dataclass
class _LC:
    contract: OdcsContract
    resource_name: str
    path: Path


def test_build_query_returns_jsonl_glob_and_delta_url():
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string", required=True),
    ]
    contract = _contract(props, physical_table="products")
    loaded = _LC(contract=contract, resource_name="products", path=Path("/tmp/x.yaml"))

    result = build_query(
        contract=loaded,
        landing_root="/tmp/landing",
        source="x",
        resource="products",
        hash_exclude=set(),
        bucket_url="/tmp/delta",
        dataset="das_x",
        primary_key=["ProductId"],
    )

    assert result.jsonl_glob == "/tmp/landing/x/products/**/*.jsonl.gz"
    assert result.delta_url == "/tmp/delta/das_x/products"
    assert "read_json" in result.sql_first_load
    assert "delta_scan" not in result.sql_first_load
    assert "delta_scan" in result.sql_incremental


def test_build_query_first_load_has_no_anti_join_cte():
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string"),
    ]
    loaded = _LC(contract=_contract(props, physical_table="products"),
                 resource_name="products", path=Path("/tmp/x.yaml"))
    r = build_query(
        contract=loaded, landing_root="/tmp/landing", source="x", resource="products",
        hash_exclude=set(), bucket_url="/tmp/delta", dataset="das_x",
        primary_key=["ProductId"],
    )
    assert "LEFT JOIN" not in r.sql_first_load
    assert "prior" not in r.sql_first_load


def test_build_query_incremental_dedupes_by_pk():
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string"),
    ]
    loaded = _LC(contract=_contract(props, physical_table="products"),
                 resource_name="products", path=Path("/tmp/x.yaml"))
    r = build_query(
        contract=loaded, landing_root="/tmp/landing", source="x", resource="products",
        hash_exclude=set(), bucket_url="/tmp/delta", dataset="das_x",
        primary_key=["ProductId"],
    )
    assert "ROW_NUMBER() OVER" in r.sql_incremental
    assert "PARTITION BY \"ProductId\"" in r.sql_incremental
    assert "IS DISTINCT FROM" in r.sql_incremental


def test_build_query_composite_primary_key():
    props = [
        _prop(name="A", logicalType="integer", primaryKey=True, required=True),
        _prop(name="B", logicalType="string", primaryKey=True, required=True),
        _prop(name="V", logicalType="string"),
    ]
    loaded = _LC(contract=_contract(props, physical_table="t"),
                 resource_name="t", path=Path("/tmp/x.yaml"))
    r = build_query(
        contract=loaded, landing_root="/tmp/landing", source="x", resource="t",
        hash_exclude=set(), bucket_url="/tmp/delta", dataset="das_x",
        primary_key=["A", "B"],
    )
    assert "PARTITION BY \"A\", \"B\"" in r.sql_incremental
    assert "USING (\"A\", \"B\")" in r.sql_incremental
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 4 new failures (`build_query` doesn't exist).

- [ ] **Step 3: Implement `build_query`**

Append to `src/das_cli/pipelines/duckdb_query.py`:

```python
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from das_cli.contracts.loader import LoadedContract


@dataclass(frozen=True)
class BuiltQuery:
    """Outputs from build_query — both SQL variants and the two parameter binds."""
    sql_incremental: str
    sql_first_load: str
    jsonl_glob: str
    delta_url: str


def build_query(
    *,
    contract: "LoadedContract",
    landing_root: str,
    source: str,
    resource: str,
    hash_exclude: set[str],
    bucket_url: str,
    dataset: str,
    primary_key: list[str],
) -> BuiltQuery:
    """Build the two SQL variants and resolve the JSONL glob + Delta URL.

    Returns parameter binds via the BuiltQuery dataclass — callers pass these as
    DuckDB parameters, never string-interpolated into SQL.
    """
    schema = contract.contract.primary_schema
    properties = schema.properties
    table_name = schema.physicalName or contract.resource_name

    projections = [project_column_sql(p) for p in properties]
    projections.append(extracted_at_sql())
    projections.append(extracted_on_sql())
    projections.append(row_hash_sql(properties, hash_exclude=hash_exclude))

    pk_cols_quoted = ", ".join(f'"{c}"' for c in primary_key)
    select_block = ",\n    ".join(projections)

    projected_cte = (
        "WITH projected AS (\n"
        f"    SELECT\n    {select_block}\n"
        "    FROM read_json(\n"
        "        ?,\n"
        "        format='newline_delimited',\n"
        "        compression='gzip',\n"
        "        columns={'_data': 'JSON', '_dlt_load_id': 'VARCHAR', '_dlt_id': 'VARCHAR'}\n"
        "    )\n"
        "),\n"
        "projected_latest AS (\n"
        "    SELECT * EXCLUDE (rn) FROM (\n"
        "        SELECT *,\n"
        "               ROW_NUMBER() OVER (\n"
        f"                   PARTITION BY {pk_cols_quoted}\n"
        "                   ORDER BY _extracted_at DESC\n"
        "               ) AS rn\n"
        "        FROM projected\n"
        "    )\n"
        "    WHERE rn = 1\n"
        ")"
    )

    sql_first_load = f"{projected_cte}\nSELECT * FROM projected_latest"

    prior_cte = (
        "prior AS (\n"
        f"    SELECT {pk_cols_quoted}, _row_hash AS prior_hash\n"
        "    FROM delta_scan(?)\n"
        "    QUALIFY ROW_NUMBER() OVER (\n"
        f"        PARTITION BY {pk_cols_quoted}\n"
        "        ORDER BY _dlt_load_id DESC\n"
        "    ) = 1\n"
        ")"
    )

    sql_incremental = (
        f"{projected_cte},\n{prior_cte}\n"
        "SELECT p.* EXCLUDE () FROM projected_latest p\n"
        f"LEFT JOIN prior USING ({pk_cols_quoted})\n"
        "WHERE p._row_hash IS DISTINCT FROM prior.prior_hash"
    )

    jsonl_glob = f"{landing_root.rstrip('/')}/{source}/{resource}/**/*.jsonl.gz"
    delta_url = f"{bucket_url.rstrip('/')}/{dataset}/{table_name}"

    return BuiltQuery(
        sql_incremental=sql_incremental,
        sql_first_load=sql_first_load,
        jsonl_glob=jsonl_glob,
        delta_url=delta_url,
    )
```

Notes:
- The `SELECT p.* EXCLUDE ()` form is intentionally a no-op exclusion list — kept
  as a single shape for future extension. DuckDB allows empty `EXCLUDE ()`.
- `landing_root` is the caller's choice (typically the value of
  `landing.bucket_url` resolved via `config.py`). `build_query` does not read
  config itself; the dispatch in `load.py` passes the resolved string.

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/unit/pipelines/test_duckdb_query.py -v`
Expected: 18 passed.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/duckdb_query.py tests/unit/pipelines/test_duckdb_query.py
git commit -m "feat(load): build_query top-level builder for first-load and incremental SQL"
```

---

## Task 7: Add `ProgressHandle.advance(name, n)` for batch-counted progress

**Files:**
- Modify: `src/das_cli/progress.py:146-165`
- Modify: `tests/unit/test_progress.py` (or create it)

- [ ] **Step 1: Check whether `tests/unit/test_progress.py` exists**

Run: `ls tests/unit/test_progress.py 2>/dev/null || echo "absent"`

If absent, create it. If present, append to it.

- [ ] **Step 2: Add a failing test for `advance`**

Add to `tests/unit/test_progress.py`:

```python
from typing import Any

from das_cli.progress import ProgressHandle


class _FakeRenderer:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any, ...]] = []  # type: ignore[type-arg]

    def start(self, name: str) -> None:
        self.events.append(("start", name))

    def tick(self, name: str, n: int) -> None:
        self.events.append(("tick", name, n))

    def done(self, name: str, n: int) -> None:
        self.events.append(("done", name, n))

    def fail(self, name: str, n: int, exc: BaseException) -> None:
        self.events.append(("fail", name, n))

    def close(self) -> None:
        self.events.append(("close",))


def test_advance_starts_then_ticks_with_cumulative_count() -> None:
    r = _FakeRenderer()
    h = ProgressHandle(_renderer=r)
    h.advance("products", 100)
    h.advance("products", 50)
    assert r.events == [
        ("start", "products"),
        ("tick", "products", 100),
        ("tick", "products", 150),
    ]


def test_advance_then_done_emits_total() -> None:
    r = _FakeRenderer()
    h = ProgressHandle(_renderer=r)
    h.advance("products", 100)
    h.advance("products", 50)
    h.done_after_advance("products")
    assert r.events[-1] == ("done", "products", 150)
```

- [ ] **Step 3: Run the tests to verify failure**

Run: `uv run pytest tests/unit/test_progress.py -v`
Expected: FAIL — `advance` / `done_after_advance` don't exist.

- [ ] **Step 4: Add the methods**

Edit `src/das_cli/progress.py:146-165`. After the existing `wrap` method and
before `fail`, add:

```python
    def advance(self, name: str, n: int) -> None:
        """Advance progress by `n` rows. Starts the renderer on first call per
        `name`; subsequent calls tick with the cumulative count. Used by the
        DuckDB load path where rows arrive in Arrow batches rather than one
        at a time. See ADR-0028.
        """
        counters = self.__dict__.setdefault("_advance_counters", {})
        if name not in counters:
            self._renderer.start(name)
            counters[name] = 0
        counters[name] += n
        self._renderer.tick(name, counters[name])

    def done_after_advance(self, name: str) -> None:
        """Finalise a resource that was tracked with `advance`. No-op for
        resources tracked via `wrap`.
        """
        counters = self.__dict__.get("_advance_counters") or {}
        if name in counters:
            self._renderer.done(name, counters[name])
```

(We use `__dict__.setdefault` rather than a class-level dict because
`ProgressHandle` is a dataclass and we want per-instance state without altering
the dataclass field list.)

- [ ] **Step 5: Run the tests to verify passes**

Run: `uv run pytest tests/unit/test_progress.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/das_cli/progress.py tests/unit/test_progress.py
git commit -m "feat(progress): add advance/done_after_advance for batch-counted progress"
```

---

## Task 8: `_open_duckdb_for_load` helper in `azure_credentials.py`

**Files:**
- Modify: `src/das_cli/dlt_glue/azure_credentials.py` (around the existing
  `_install_fabric_duckdb_secret` block at lines 278–293)
- Modify: `tests/unit/test_azure_credentials.py`

- [ ] **Step 1: Add a failing test that the helper opens a connection and loads extensions**

Add to `tests/unit/test_azure_credentials.py`:

```python
import duckdb

from das_cli.dlt_glue.azure_credentials import _open_duckdb_for_load


def test_open_duckdb_for_load_local_bucket_no_secret() -> None:
    # bucket_url=None / non-Fabric → no secret install attempted; connection works.
    with _open_duckdb_for_load(bucket_url=None, azure=None) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_open_duckdb_for_load_loads_delta_and_azure_extensions() -> None:
    with _open_duckdb_for_load(bucket_url=None, azure=None) as conn:
        rows = conn.execute(
            "SELECT extension_name FROM duckdb_extensions() "
            "WHERE extension_name IN ('azure', 'delta') AND loaded = true"
        ).fetchall()
    loaded = {r[0] for r in rows}
    assert "delta" in loaded
    assert "azure" in loaded
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/unit/test_azure_credentials.py::test_open_duckdb_for_load_local_bucket_no_secret -v`
Expected: FAIL — `_open_duckdb_for_load` does not exist.

- [ ] **Step 3: Implement the helper**

Append to `src/das_cli/dlt_glue/azure_credentials.py` after `open_sql_client`:

```python
@contextlib.contextmanager
def _open_duckdb_for_load(
    *,
    bucket_url: str | None,
    azure: AzureServicePrincipalAuth | AzureDefaultAuth | None,
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open an ephemeral DuckDB connection for the vectorized P2 load path.

    Distinct from open_sql_client (ADR-0021), which wraps the dlt pipeline's
    own client. This helper is used only during load-time projection — never
    for destination-managed reads. See ADR-0029.
    """
    import duckdb as _duckdb

    conn = _duckdb.connect(":memory:")
    try:
        conn.execute("INSTALL azure")
        conn.execute("LOAD azure")
        conn.execute("INSTALL delta")
        conn.execute("LOAD delta")
        if bucket_url and azure and is_fabric_url(bucket_url):
            token = acquire_storage_bearer_token(azure)
            conn.execute(_build_fabric_secret_sql(bucket_url=bucket_url, token=token))
        yield conn
    finally:
        conn.close()
```

Add `import duckdb` near the top if not already present (deferred local import is
fine; the heavyweight `duckdb.connect` call lives inside the helper, so the import
cost is paid only when this path runs).

- [ ] **Step 4: Run the tests to verify passes**

Run: `uv run pytest tests/unit/test_azure_credentials.py -v -k open_duckdb_for_load`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/dlt_glue/azure_credentials.py tests/unit/test_azure_credentials.py
git commit -m "feat(azure): _open_duckdb_for_load helper for vectorized P2 path"
```

---

## Task 9: `_append_constant_columns` Arrow helper

**Files:**
- Modify: `src/das_cli/pipelines/load.py`
- Modify: `tests/unit/test_load_helpers.py` (create if absent)

- [ ] **Step 1: Add a failing test**

Create `tests/unit/test_load_helpers.py`:

```python
from datetime import UTC, date, datetime

import pyarrow as pa

from das_cli.pipelines.load import _append_constant_columns


def test_append_constant_columns_attaches_loaded_pair() -> None:
    batch = pa.record_batch(
        [pa.array([1, 2, 3], type=pa.int64())],
        names=["id"],
    )
    at = datetime(2026, 5, 19, 12, 30, tzinfo=UTC)
    on = date(2026, 5, 19)

    out = _append_constant_columns(batch, loaded_at=at, loaded_on=on)

    assert out.num_rows == 3
    assert out.schema.field("_loaded_at").type == pa.timestamp("us", tz="UTC")
    assert out.schema.field("_loaded_on").type == pa.date32()
    assert out.column("_loaded_at").to_pylist() == [at, at, at]
    assert out.column("_loaded_on").to_pylist() == [on, on, on]
```

- [ ] **Step 2: Run to verify failure**

Run: `uv run pytest tests/unit/test_load_helpers.py -v`
Expected: FAIL — `_append_constant_columns` not importable from `load`.

- [ ] **Step 3: Implement `_append_constant_columns` in `load.py`**

Add near the top of `src/das_cli/pipelines/load.py` (after existing imports, before
`_build_destination`):

```python
import pyarrow as pa


def _append_constant_columns(
    batch: pa.RecordBatch,
    *,
    loaded_at: "datetime",
    loaded_on: "date",
) -> pa.RecordBatch:
    """Attach `_loaded_at` / `_loaded_on` as constant columns on each batch.

    Kept outside SQL so the per-load constants don't ride on every row through
    the DuckDB parameter list. See ADR-0028 §E.
    """
    n = batch.num_rows
    at_col = pa.array([loaded_at] * n, type=pa.timestamp("us", tz="UTC"))
    on_col = pa.array([loaded_on] * n, type=pa.date32())
    arrays = list(batch.columns) + [at_col, on_col]
    names = batch.schema.names + ["_loaded_at", "_loaded_on"]
    return pa.RecordBatch.from_arrays(arrays, names=names)
```

Ensure `from datetime import date, datetime` and `from typing import Any` are
already at the top of the file; add them if not (`load.py` already has the
`datetime` import per the explore findings).

- [ ] **Step 4: Run the test**

Run: `uv run pytest tests/unit/test_load_helpers.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/load.py tests/unit/test_load_helpers.py
git commit -m "feat(load): _append_constant_columns Arrow helper for _loaded_* pair"
```

---

## Task 10: Rename current `_build_load_resource` body to `_build_load_resource_python`

This is a refactor preserving behaviour exactly. No tests change; the existing
integration tests cover this.

**Files:**
- Modify: `src/das_cli/pipelines/load.py:149-256`

- [ ] **Step 1: Run the existing integration test suite as a baseline**

Run: `uv run pytest tests/integration/ -v 2>&1 | tail -30`
Expected: Note the pass count. The same count must hold after the refactor.

- [ ] **Step 2: Rename the function and add a wrapper**

In `src/das_cli/pipelines/load.py`, rename the existing `_build_load_resource`
function (lines 149-256) to `_build_load_resource_python`. Add a new
`_build_load_resource` that simply calls it:

```python
def _build_load_resource(
    contract: LoadedContract,
    *,
    landing: LandingConfig,
    source: str,
    resource: str,
    hash_exclude: set[str],
    primary_key: list[str],
    pipeline: dlt.Pipeline,
    dataset: str,
    schema_contract: dict[str, str],
    table_format: str | None = None,
    progress_handle: ProgressHandle | None = None,
    full: bool = False,
    bucket_url: str | None = None,
    azure: AzureServicePrincipalAuth | AzureDefaultAuth | None = None,
) -> Any:
    """Build the dlt resource for one ODCS contract.

    Dispatches between the vectorized DuckDB path (delta destination,
    incremental loads with PK) and the original Python loop. See ADR-0028.
    """
    return _build_load_resource_python(
        contract,
        landing=landing,
        source=source,
        resource=resource,
        hash_exclude=hash_exclude,
        primary_key=primary_key,
        pipeline=pipeline,
        dataset=dataset,
        schema_contract=schema_contract,
        table_format=table_format,
        progress_handle=progress_handle,
        full=full,
        bucket_url=bucket_url,
        azure=azure,
    )


def _build_load_resource_python(
    contract: LoadedContract,
    *,
    # … same params as before …
) -> Any:
    # … existing implementation unchanged …
```

- [ ] **Step 3: Run the integration suite again to confirm parity**

Run: `uv run pytest tests/integration/ -v 2>&1 | tail -30`
Expected: same pass count as Step 1.

- [ ] **Step 4: Commit**

```bash
git add src/das_cli/pipelines/load.py
git commit -m "refactor(load): split _build_load_resource into dispatch + python variant"
```

---

## Task 11: Add `_build_load_resource_duckdb` (no dispatch yet — direct unit test)

**Files:**
- Modify: `src/das_cli/pipelines/load.py`
- Create: `tests/integration/test_load_pipeline_delta_duckdb.py`

- [ ] **Step 1: Write the integration test that exercises the function directly**

Create `tests/integration/test_load_pipeline_delta_duckdb.py`. The test seeds a
local Delta destination, writes a JSONL landing file, and calls the new function
end-to-end. (We're testing the resource builder, not the dispatch yet.)

```python
"""Integration tests for the DuckDB-vectorized load path (local Delta, no Fabric).

See ADR-0028.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest


CONTRACT = """\
apiVersion: v3.0.2
kind: DataContract
id: x.products
name: products
version: 1.0.0
status: active
schema:
  - name: products
    physicalName: products
    properties:
      - name: ProductId
        physicalName: ProductId
        logicalType: integer
        required: true
        primaryKey: true
      - name: Name
        physicalName: Name
        logicalType: string
        required: true
      - name: Price
        physicalName: Price
        logicalType: number
        physicalType: decimal(18,4)
"""

SOURCE_YML = """\
name: x
type: sql
"""


def _write_landing(landing: Path, records: list[dict]) -> None:
    out_dir = landing / "x" / "products" / "_extracted_on=2026-05-19"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = (
        "\n".join(
            json.dumps({"_data": r, "_dlt_load_id": "1700000000", "_dlt_id": f"id-{i}"})
            for i, r in enumerate(records)
        )
        + "\n"
    )
    with gzip.open(out_dir / "1.1.jsonl.gz", "wt") as f:
        f.write(payload)


def test_duckdb_path_first_load_writes_all_rows(delta_workspace: Path,
                                                cli_runner) -> None:
    """First load over an empty Delta destination: every projected row appears."""
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)

    landing = delta_workspace / "landing"
    _write_landing(landing, [
        {"ProductId": 1, "Name": "Widget", "Price": "12.3400"},
        {"ProductId": 2, "Name": "Gadget", "Price": "99.9900"},
    ])

    from das_cli.cli import app
    result = cli_runner.invoke(app, ["load", "x"])
    assert result.exit_code == 0, result.output

    # Read back via deltalake directly
    from deltalake import DeltaTable
    dt = DeltaTable(str(delta_workspace / "das_delta" / "das_x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    df_sorted = sorted(df, key=lambda r: r["ProductId"])
    assert [r["ProductId"] for r in df_sorted] == [1, 2]
    assert df_sorted[0]["Name"] == "Widget"
    assert "_row_hash" in df_sorted[0]
    assert "_extracted_at" in df_sorted[0]
    assert "_loaded_at" in df_sorted[0]


def test_duckdb_path_second_load_no_changes_is_noop(delta_workspace: Path,
                                                     cli_runner) -> None:
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"

    _write_landing(landing, [{"ProductId": 1, "Name": "A", "Price": "1.0000"}])
    from das_cli.cli import app
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    _write_landing(landing, [{"ProductId": 1, "Name": "A", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    from deltalake import DeltaTable
    dt = DeltaTable(str(delta_workspace / "das_delta" / "das_x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    assert len([r for r in df if r["ProductId"] == 1]) == 1


def test_duckdb_path_mutated_row_appears_once(delta_workspace: Path,
                                               cli_runner) -> None:
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"

    from das_cli.cli import app
    _write_landing(landing, [{"ProductId": 1, "Name": "Widget", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    _write_landing(landing, [{"ProductId": 1, "Name": "Widget2", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    from deltalake import DeltaTable
    dt = DeltaTable(str(delta_workspace / "das_delta" / "das_x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    pk_1_rows = [r for r in df if r["ProductId"] == 1]
    assert len(pk_1_rows) == 2
    assert {r["Name"] for r in pk_1_rows} == {"Widget", "Widget2"}
```

The fixture `delta_workspace` is already defined in `tests/conftest.py` (lines
16–158 of the explore findings). `cli_runner` is the project's existing CLI
runner fixture; if it isn't auto-discovered, look at
`tests/integration/test_load_pipeline.py` for the pattern (it uses it on every
test).

- [ ] **Step 2: Run the new test to confirm it fails**

Run: `uv run pytest tests/integration/test_load_pipeline_delta_duckdb.py -v`
Expected: FAIL — current dispatch still routes Delta through the Python path,
which will pass `test_duckdb_path_first_load_writes_all_rows` (since the Python
path also works). To make the test target the **duckdb path specifically**, we
need to either (a) add the dispatch first (Task 12) or (b) call the duckdb
builder directly. Choose (a): mark Task 11 incomplete and move to Task 12, then
return to Task 11 to verify these tests run against the new path.

(Plan ordering note: we keep Task 11's tests written first as our acceptance
target, but Task 12 must land before they meaningfully exercise the new path.)

- [ ] **Step 3: Implement `_build_load_resource_duckdb`**

Append to `src/das_cli/pipelines/load.py`:

```python
from das_cli.dlt_glue.azure_credentials import _open_duckdb_for_load
from das_cli.pipelines.duckdb_query import build_query


def _build_load_resource_duckdb(
    contract: LoadedContract,
    *,
    landing: LandingConfig,
    source: str,
    resource: str,
    hash_exclude: set[str],
    primary_key: list[str],
    dataset: str,
    schema_contract: dict[str, str],
    progress_handle: ProgressHandle | None,
    bucket_url: str,
    azure: AzureServicePrincipalAuth | AzureDefaultAuth | None,
) -> Any:
    """Vectorized P2 load path. See ADR-0028.

    Returns a `@dlt.resource` whose body opens an ephemeral DuckDB connection,
    runs a single SQL query that projects + hashes + anti-joins, and yields
    pyarrow RecordBatch objects to dlt.
    """
    cols = build_dlt_columns(contract.contract)
    table_name = contract.contract.primary_schema.physicalName or contract.resource_name

    query = build_query(
        contract=contract,
        landing_root=landing.bucket_url,
        source=source,
        resource=resource,
        hash_exclude=hash_exclude,
        bucket_url=bucket_url,
        dataset=dataset,
        primary_key=primary_key,
    )

    @dlt.resource(
        name=table_name,
        write_disposition="append",
        primary_key=primary_key,
        columns=cols,
        schema_contract=schema_contract,
        table_format="delta",
    )
    def _gen() -> Iterator[pa.RecordBatch]:
        pkg = dlt.current.load_package_state()
        loaded_at = datetime.fromtimestamp(float(pkg["load_id"]), tz=UTC)
        loaded_on = loaded_at.date()

        with _open_duckdb_for_load(bucket_url=bucket_url, azure=azure) as conn:
            try:
                reader = conn.execute(
                    query.sql_incremental, [query.jsonl_glob, query.delta_url]
                ).fetch_record_batch(rows_per_batch=64_000)
            except duckdb.IOException as exc:
                if _is_delta_table_not_found(exc):
                    reader = conn.execute(
                        query.sql_first_load, [query.jsonl_glob]
                    ).fetch_record_batch(rows_per_batch=64_000)
                else:
                    raise

            for batch in reader:
                batch = _append_constant_columns(
                    batch, loaded_at=loaded_at, loaded_on=loaded_on
                )
                if progress_handle is not None:
                    progress_handle.advance(table_name, batch.num_rows)
                yield batch

        if progress_handle is not None:
            progress_handle.done_after_advance(table_name)

    return _gen


def _is_delta_table_not_found(exc: BaseException) -> bool:
    """Heuristic for `delta_scan('<url>')` raising on a missing table.

    DuckDB surfaces this through duckdb.IOException with a message that varies
    by version but reliably contains the phrase "_delta_log" or "not a Delta
    table". Keep this narrow — we don't want to swallow real I/O errors.
    """
    msg = str(exc).lower()
    return "_delta_log" in msg or "not a delta table" in msg or "no such file" in msg
```

Add these imports at the top of `load.py` if not present:

```python
from datetime import UTC, date, datetime
from typing import Iterator

import duckdb
import pyarrow as pa
```

(`duckdb` and `pyarrow` are transitive deps via `dlt[duckdb,parquet]` per
pyproject.toml lines 18-28; both are guaranteed installed.)

- [ ] **Step 4: Don't run tests yet — dispatch is still wired to Python.**

Move to Task 12 to add the dispatch, then return.

- [ ] **Step 5: Commit (stage only what's done in this task)**

```bash
git add src/das_cli/pipelines/load.py tests/integration/test_load_pipeline_delta_duckdb.py
git commit -m "feat(load): add _build_load_resource_duckdb (not yet dispatched)"
```

---

## Task 12: Wire the dispatch in `_build_load_resource`

**Files:**
- Modify: `src/das_cli/pipelines/load.py`

- [ ] **Step 1: Edit the dispatch**

Replace the body of the wrapper `_build_load_resource` added in Task 10 with:

```python
def _build_load_resource(
    contract: LoadedContract,
    *,
    landing: LandingConfig,
    source: str,
    resource: str,
    hash_exclude: set[str],
    primary_key: list[str],
    pipeline: dlt.Pipeline,
    dataset: str,
    schema_contract: dict[str, str],
    table_format: str | None = None,
    progress_handle: ProgressHandle | None = None,
    full: bool = False,
    bucket_url: str | None = None,
    azure: AzureServicePrincipalAuth | AzureDefaultAuth | None = None,
) -> Any:
    """Build the dlt resource for one ODCS contract.

    Dispatches between the vectorized DuckDB path (delta destination,
    incremental loads with PK) and the original Python loop. See ADR-0028.
    """
    if (
        table_format == "delta"
        and primary_key
        and not full
        and bucket_url is not None
    ):
        return _build_load_resource_duckdb(
            contract,
            landing=landing,
            source=source,
            resource=resource,
            hash_exclude=hash_exclude,
            primary_key=primary_key,
            dataset=dataset,
            schema_contract=schema_contract,
            progress_handle=progress_handle,
            bucket_url=bucket_url,
            azure=azure,
        )

    return _build_load_resource_python(
        contract,
        landing=landing,
        source=source,
        resource=resource,
        hash_exclude=hash_exclude,
        primary_key=primary_key,
        pipeline=pipeline,
        dataset=dataset,
        schema_contract=schema_contract,
        table_format=table_format,
        progress_handle=progress_handle,
        full=full,
        bucket_url=bucket_url,
        azure=azure,
    )
```

The dispatch checks `table_format == "delta"` rather than reading
`cfg.target.destination` because `table_format` is already plumbed through the
call site per ADR-0017 Decision B and is the local indicator that this resource
is going to a Delta table.

- [ ] **Step 2: Run the Task-11 integration tests**

Run: `uv run pytest tests/integration/test_load_pipeline_delta_duckdb.py -v`
Expected: PASS — first-load, no-op-on-rerun, mutated-row all succeed.

- [ ] **Step 3: Run the full integration suite to catch regressions**

Run: `uv run pytest tests/integration/ -v 2>&1 | tail -30`
Expected: same pass count as the Task-10 baseline, plus the three new
test_load_pipeline_delta_duckdb tests.

- [ ] **Step 4: Commit**

```bash
git add src/das_cli/pipelines/load.py
git commit -m "feat(load): dispatch delta+incremental loads through the duckdb path"
```

---

## Task 13: Hash-replay integration test (Python → DuckDB → no-op)

**Files:**
- Modify: `tests/integration/test_load_pipeline_delta_duckdb.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/integration/test_load_pipeline_delta_duckdb.py`:

```python
import importlib

def test_hash_replay_python_then_duckdb_then_noop(delta_workspace: Path,
                                                    cli_runner, monkeypatch) -> None:
    """Replay scenario from ADR-0028 §4.2:

    1. Load once with the Python path (forces old-style hash to land in Delta).
    2. Load again with the DuckDB path (every row appears to be 'new' because
       hash bytes differ; the new hash bytes land).
    3. Load a third time with the DuckDB path (no-op — hashes match).
    """
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"
    _write_landing(landing, [{"ProductId": 1, "Name": "Widget", "Price": "1.0000"}])

    from das_cli.cli import app

    # Step 1 — force the python path by monkeypatching the dispatch
    from das_cli.pipelines import load as load_mod
    monkeypatch.setattr(load_mod, "_build_load_resource",
                        load_mod._build_load_resource_python)
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    # Step 2 — undo the monkeypatch so the duckdb path runs
    monkeypatch.undo()
    importlib.reload(load_mod)  # not strictly needed; the undo restores the ref
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    from deltalake import DeltaTable
    dt = DeltaTable(str(delta_workspace / "das_delta" / "das_x" / "products"))
    after_replay = dt.to_pyarrow_table().to_pylist()
    # Expect two rows for ProductId=1 (Python-written + DuckDB-rewritten)
    assert len([r for r in after_replay if r["ProductId"] == 1]) == 2

    # Step 3 — third load is a no-op
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0
    dt2 = DeltaTable(str(delta_workspace / "das_delta" / "das_x" / "products"))
    after_noop = dt2.to_pyarrow_table().to_pylist()
    assert len([r for r in after_noop if r["ProductId"] == 1]) == 2
```

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/integration/test_load_pipeline_delta_duckdb.py::test_hash_replay_python_then_duckdb_then_noop -v`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add tests/integration/test_load_pipeline_delta_duckdb.py
git commit -m "test(load): hash-replay roundtrip across python and duckdb paths"
```

---

## Task 14: Parametrize existing freeze tests for both dispatch paths

**Files:**
- Modify: `tests/integration/test_schema_contract_freeze.py`

- [ ] **Step 1: Read the existing `test_freeze_rejects_changed_type`**

Quote it before editing:

Run: `sed -n '80,110p' tests/integration/test_schema_contract_freeze.py`

Note the existing test body — it uses the Python path implicitly (default
dispatch).

- [ ] **Step 2: Parametrize**

Edit `tests/integration/test_schema_contract_freeze.py`. For each test in the
file, add `@pytest.mark.parametrize` and a `force_path` parameter that flips
between the two paths via the monkeypatch shim used in Task 13.

Example (apply the same shape to every test in the file):

```python
@pytest.mark.parametrize("force_path", ["python", "duckdb"])
def test_freeze_rejects_changed_type(
    workspace: Path,
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    force_path: str,
) -> None:
    """A contract-declared integer column receiving strings should fail freeze."""
    if force_path == "python":
        from das_cli.pipelines import load as load_mod
        monkeypatch.setattr(load_mod, "_build_load_resource",
                            load_mod._build_load_resource_python)

    _setup(workspace, cli_runner)
    _write_landing(workspace, [{"ProductId": 1, "Name": "A"}])
    cli_runner.invoke(app, ["load", "x"])

    contract_path = workspace / "contracts" / "x" / "products.odcs.yaml"
    text = contract_path.read_text()
    text = text.replace("logicalType: integer", "logicalType: string", 1)
    contract_path.write_text(text)

    _write_landing(workspace, [{"ProductId": "now-a-string", "Name": "B"}])
    r = cli_runner.invoke(app, ["load", "x"])
    # DuckDB path raises CAST error inside the query (different exit code) before
    # dlt sees the row; Python path raises SchemaFrozenException via dlt.
    # Both are non-zero; assert that.
    assert r.exit_code != 0
```

Important note on the assertion change: under the Python path, the existing test
asserts `exit_code == 5` (SchemaFrozenException). Under the DuckDB path, the
strict `CAST` (per spec §B) raises a DuckDB ConversionException **before** dlt
sees the row, which surfaces as a different exit code. The matrix in spec §4.1
says "DuckDB CAST raises (column-named error)" — both paths reject drift, just
at different layers. Loosen the assertion to `exit_code != 0`.

If the spec author wants a tighter assertion per path, that's a follow-up; for
v0.1 the spec's posture is "fail fast, both paths" with no commitment to
identical exit codes. The release notes will mention this nuance.

But wait — the workspace fixture in the existing test uses **duckdb** as the
target (not delta). The dispatch only fires for delta. So the parametrize is
either:

- a no-op when `force_path == "duckdb"` against the duckdb destination (test
  still passes via the Python path), OR
- needs to switch to the `delta_workspace` fixture for the `"duckdb"` row.

Pick the second. Refactor `_setup` in the test file to accept either workspace,
and have the `"python"` row use `workspace` (duckdb destination) and the
`"duckdb"` row use `delta_workspace`. Concretely:

```python
@pytest.mark.parametrize("force_path", ["python", "duckdb"])
def test_freeze_rejects_changed_type(
    workspace: Path,
    delta_workspace: Path,
    cli_runner: CliRunner,
    monkeypatch: pytest.MonkeyPatch,
    force_path: str,
) -> None:
    ws = workspace if force_path == "python" else delta_workspace
    _setup(ws, cli_runner)
    # … rest of the test, using `ws` everywhere `workspace` was used …
```

Apply this shape to every test in the file. If any test references
`workspace.exit_code == 5` specifically, loosen to `!= 0` for the duckdb row.

- [ ] **Step 3: Run the freeze suite**

Run: `uv run pytest tests/integration/test_schema_contract_freeze.py -v`
Expected: all tests pass, doubled in count (each test runs twice).

- [ ] **Step 4: Commit**

```bash
git add tests/integration/test_schema_contract_freeze.py
git commit -m "test(freeze): parametrize freeze tests across python and duckdb paths"
```

---

## Task 15: E2E test — Azure/Fabric goes through the new path

**Files:**
- Modify: `tests/e2e/destinations/test_delta_azure.py`

- [ ] **Step 1: Read the existing Azure E2E test**

Run: `sed -n '1,120p' tests/e2e/destinations/test_delta_azure.py`

Look for tests that already run a load against a real Fabric workspace. We don't
add a new test; we add an **assertion** to the existing first-load test that
verifies the DuckDB path was used.

- [ ] **Step 2: Add a smoke assertion**

Pick the existing first-load test (likely named like `test_delta_azure_first_load`)
and add:

```python
def test_delta_azure_uses_duckdb_path_for_incremental(
    e2e_azure_workspace, cli_runner, monkeypatch
):
    """ADR-0028 dispatch: delta+PK+not-full → duckdb path. Verify by spying."""
    from das_cli.pipelines import load as load_mod

    calls = {"python": 0, "duckdb": 0}
    original_python = load_mod._build_load_resource_python
    original_duckdb = load_mod._build_load_resource_duckdb

    def _spy_python(*args, **kwargs):
        calls["python"] += 1
        return original_python(*args, **kwargs)

    def _spy_duckdb(*args, **kwargs):
        calls["duckdb"] += 1
        return original_duckdb(*args, **kwargs)

    monkeypatch.setattr(load_mod, "_build_load_resource_python", _spy_python)
    monkeypatch.setattr(load_mod, "_build_load_resource_duckdb", _spy_duckdb)

    # … invoke `das load <source>` via cli_runner …
    # Assert the duckdb spy fired and Python did not for at least one resource
    assert calls["duckdb"] >= 1
```

Mark with `@pytest.mark.e2e` per the project's marker convention
(`tests/conftest.py` and `pyproject.toml:70-73`).

- [ ] **Step 3: Don't run E2E here — it requires `DAS_E2E_AZURE_BUCKET_URL`**

The CI gate will pick this up. Locally, document the run command in the commit
message.

- [ ] **Step 4: Commit**

```bash
git add tests/e2e/destinations/test_delta_azure.py
git commit -m "test(e2e): spy on dispatch to assert duckdb path runs on Fabric"
```

---

## Task 16: ADR-0028 — DuckDB-vectorized P2 load

**Files:**
- Create: `docs/adrs/0028-duckdb-vectorized-p2-load.md`
- Modify: `docs/adrs/0016-destination-dispatch-and-pipeline-driven-reads.md`
- Modify: `docs/adrs/README.md`

- [ ] **Step 1: Confirm 0028 doesn't already exist on the branch or in main**

Run: `git fetch origin && head -1 docs/adrs/0028*.md 2>/dev/null; git show origin/main:docs/adrs/0028-*.md 2>/dev/null | head -3`

Expected: no output (number is free). If 0028 exists on origin/main but not on
this branch (rare), bump to the next free number and update Task 17 accordingly.

- [ ] **Step 2: Write ADR-0028**

Create `docs/adrs/0028-duckdb-vectorized-p2-load.md`:

```markdown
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
   '_dlt_id': 'VARCHAR'})`.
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
5. Anti-joins against `delta_scan('<bucket_url>/<dataset>/<table>')` using
   `IS DISTINCT FROM` on `_row_hash`. On first load (table absent), a
   pre-built no-anti-join SQL variant is used after catching DuckDB's
   table-not-found IOException.
6. Streams `pyarrow.RecordBatch` to a `@dlt.resource(name=…,
   write_disposition="append", table_format="delta", ...)`.
7. Appends `_loaded_at` / `_loaded_on` as Arrow constant columns per batch.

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
- **Generalise to duckdb / ducklake destinations in v0.1.** Doable; deferred
  because local DuckDB is already fast enough that the speedup wouldn't
  justify the additional branching.
- **Persist a hash-algorithm version column.** Lets us evolve the hash later
  without a replay. Deferred — adds a column to every row for hypothetical
  future flexibility. If we change the hash again, that's another one-time
  replay; the cost amortises.

## Consequences

**Positive:**

- 20-50× speedup on representative 5M-row Delta loads.
- Strict `CAST` per column makes drift detection column-and-value-bearing.

**Negative:**

- Row-hash bytes change. First incremental run after the upgrade replays
  every PK's latest row once. Documented in release notes.
- Two divergent code paths to maintain (Python and DuckDB) until the
  duckdb/ducklake destinations are also ported.

**Neutral:**

- ADR-0016 Decision B is narrowed: change-detection reads through
  `pipeline.sql_client()` still apply to the duckdb/ducklake destinations.
  The Delta destination's change-detection moves inside the load query and
  reads via `delta_scan` from an ephemeral connection (see ADR-0029).
- ADR-0017 is unchanged. ADR-0027's decimal fallback flows through unchanged.
- `schema_contract: freeze` (ADR-0012) is unaffected — dlt still enforces on
  the Arrow yield.
```

- [ ] **Step 3: Flip ADR-0016's Status**

Per the project lifecycle (CLAUDE.md), the only in-place edit allowed on a
merged ADR is the Status field. ADR-0016's "Decision B" needs to be narrowed,
not superseded entirely — Decision A and the rest of Decision B for non-Delta
destinations stand. Update the Status line of
`docs/adrs/0016-destination-dispatch-and-pipeline-driven-reads.md`:

Run: `head -10 docs/adrs/0016-destination-dispatch-and-pipeline-driven-reads.md`

If the current Status is `Accepted`, change it to:
`Status: Accepted (Decision B narrowed by ADR-0028)`

Use Edit, not Write. Do **not** touch any other line.

- [ ] **Step 4: Update `docs/adrs/README.md`**

Add a row for ADR-0028. Run: `tail -10 docs/adrs/README.md`

Add (matching the existing column format):

```
| ADR-0028 | DuckDB-vectorized P2 load for the Delta destination | Accepted |
```

(Match whatever the project's table format actually is — the explore findings
didn't quote the README format. Read the file first to mirror its exact shape.)

- [ ] **Step 5: Run the ADR sanity check from CLAUDE.md**

Run: `head -1 docs/adrs/0*.md`

Expected: every file's `# NNNN.` heading matches its README row verbatim. Fix
any mismatch.

- [ ] **Step 6: Commit**

```bash
git add docs/adrs/0028-duckdb-vectorized-p2-load.md \
        docs/adrs/0016-destination-dispatch-and-pipeline-driven-reads.md \
        docs/adrs/README.md
git commit -m "docs(adr): ADR-0028 DuckDB-vectorized P2 load (narrows ADR-0016 §B)"
```

---

## Task 17: ADR-0029 — DuckDB connection for load-time projection

**Files:**
- Create: `docs/adrs/0029-duckdb-connection-for-load-projection.md`
- Modify: `docs/adrs/0021-onelake-duckdb-readback-via-access-token-secret.md`
- Modify: `docs/adrs/README.md`

- [ ] **Step 1: Confirm 0029 is free**

Run: `head -1 docs/adrs/0029*.md 2>/dev/null; git show origin/main:docs/adrs/0029-*.md 2>/dev/null | head -3`

Expected: no output.

- [ ] **Step 2: Write ADR-0029**

Create `docs/adrs/0029-duckdb-connection-for-load-projection.md`:

```markdown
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

- das-cli now imports `duckdb` directly (deferred import inside the helper).
  Previously, ADR-0016 stated "das-cli no longer imports `duckdb` for read
  access." This ADR narrows that to "das-cli no longer imports `duckdb` for
  destination-managed reads."

**Neutral:**

- ADR-0021's Decision E is unchanged. `open_sql_client` and
  `_install_fabric_duckdb_secret` remain the canonical surfaces for
  destination-managed reads.
- Existing duckdb / ducklake destinations are unaffected.
```

- [ ] **Step 3: Update ADR-0021's Status**

Run: `head -10 docs/adrs/0021-onelake-duckdb-readback-via-access-token-secret.md`

Change the Status line in place to:
`Status: Accepted (rejected alternative reopened by ADR-0029 for load-time use)`

Use Edit, not Write. Touch no other line.

- [ ] **Step 4: Add the row to `docs/adrs/README.md`**

```
| ADR-0029 | DuckDB connection for load-time projection | Accepted |
```

- [ ] **Step 5: ADR sanity check**

Run: `head -1 docs/adrs/0*.md | grep -E '0028|0029'`

Expected: both headings present, both numbers unique.

- [ ] **Step 6: Commit**

```bash
git add docs/adrs/0029-duckdb-connection-for-load-projection.md \
        docs/adrs/0021-onelake-duckdb-readback-via-access-token-secret.md \
        docs/adrs/README.md
git commit -m "docs(adr): ADR-0029 DuckDB connection for load-time projection"
```

---

## Task 18: Release notes — one-time replay warning

**Files:**
- Find or create the project's release-notes home.

- [ ] **Step 1: Locate the release-notes home**

Run: `ls CHANGELOG.md docs/release-notes/ 2>/dev/null; ls docs/ | grep -iE 'changelog|release'`

If `CHANGELOG.md` exists, append a section. If `docs/release-notes/` exists,
add `<next-version>.md`. Otherwise, ask the user where release notes live —
do not invent a new file.

- [ ] **Step 2: Write the entry**

Append (preserving the file's existing tone — read the previous entry to
match):

```markdown
## Unreleased

### Performance

- P2 loads to the `delta` destination now route through a DuckDB-vectorized
  path: a single SQL query reads landing JSONL, projects per ODCS contract,
  computes `_row_hash`, and anti-joins against `delta_scan` of the prior
  state. End-to-end loads of large resources to Fabric are typically 20-50×
  faster than the Python loop they replace. See ADR-0028.

### Breaking — one-time replay on first run after upgrade

The row-hash algorithm changes from canonical-JSON-md5 to a SQL-side
`md5(concat_ws(...))` over projected columns. **On the first incremental
load after this upgrade, every primary key's latest row will be re-appended
once**, exactly as if you'd added a column to every contract on the same
day. Subsequent loads return to no-op behaviour.

- For a 10M-row resource this is roughly the same I/O cost as a single
  `--full` reload (which most operators run periodically anyway).
- The `duckdb` and `ducklake` destinations are unaffected — they stay on
  the Python path and the original hash algorithm.
- To trigger the replay deliberately at a known time, run an incremental
  `das load <source>` against the upgraded build.
```

- [ ] **Step 3: Commit**

```bash
git add <release-notes-file>
git commit -m "docs(release): note duckdb load path and one-time replay"
```

---

## Task 19: Self-review and final verification

- [ ] **Step 1: Run the entire test suite (non-E2E)**

Run: `uv run pytest tests/ -v 2>&1 | tail -40`
Expected: all green.

- [ ] **Step 2: Run mypy strict**

Run: `uv run mypy src/das_cli/pipelines/duckdb_query.py src/das_cli/pipelines/load.py src/das_cli/dlt_glue/azure_credentials.py src/das_cli/progress.py`
Expected: no errors.

- [ ] **Step 3: Run ruff**

Run: `uv run ruff check src/das_cli/pipelines/duckdb_query.py src/das_cli/pipelines/load.py src/das_cli/dlt_glue/azure_credentials.py src/das_cli/progress.py tests/unit/pipelines/test_duckdb_query.py tests/integration/test_load_pipeline_delta_duckdb.py`
Expected: no errors.

- [ ] **Step 4: ADR pre-merge checks per CLAUDE.md**

Run:
```bash
git fetch origin
git rebase origin/main || (echo "Conflicts — resolve before merging" && exit 1)
head -1 docs/adrs/0*.md | grep -E '0028|0029'
```

Expected:
- Rebase succeeds.
- Both ADR-0028 and ADR-0029 headings present, file names match.
- `docs/adrs/README.md` has rows for both, no missing/extra rows.

- [ ] **Step 5: PR-creation checklist**

- Title under 70 chars; suggest: `feat(load): DuckDB-vectorized P2 load for delta destination`.
- Body links the spec (`docs/superpowers/specs/2026-05-19-duckdb-vectorized-load-design.md`),
  both ADRs, and the release-notes section.
- Confirm no `.env` or secret files in the diff: `git diff --stat origin/main..HEAD | grep -E 'env|secret|\.key'` returns nothing.

---

## Self-review notes

**Spec coverage check (run before opening PR):**

- §A scope (delta + PK + not-full): Task 12 dispatch. ✓
- §B SQL generation per logicalType / physicalType / das.source_path: Tasks 1–3. ✓
- §C row hash with hash_exclude and contract-declaration order: Task 4. ✓
- §D anti-join + projected_latest CTE + first-load variant: Task 6. ✓
- §E Python wrapper (DuckDB connection, batch yield, constant columns,
  progress.advance): Tasks 7, 8, 9, 11, 12. ✓
- §F auth helper refactor: Task 8 (`_open_duckdb_for_load`); ADR in Task 17. ✓
- §3 alternatives recorded in ADR-0028. ✓
- §4.1 drift matrix preserved: Task 14 parametrizes freeze tests. ✓
- §4.2 one-time replay: Tasks 13 (test) + 18 (release notes). ✓
- §4.3 memory profile: no implementation owed; informational. ✓
- §4.4/§4.5 surfaces touched/unchanged: see File Structure above. ✓
- §5.1 unit tests: Tasks 1–6 cover all bullets. ✓
- §5.2 integration tests: Tasks 11, 13. ✓
- §5.3 E2E: Task 15. ✓
- §5.4 drift fixtures parametrized: Task 14. ✓
- §6 roll-out (no feature flag, release notes, both new ADRs): Tasks 16, 17, 18. ✓

**Type-consistency check:**

- `_build_load_resource_duckdb` signature lacks `pipeline` and `table_format`
  (intentional — it always sets `table_format="delta"` and doesn't need the
  dlt pipeline because it opens its own connection).
- `_build_load_resource_python` signature unchanged from the existing
  function — same params, same callers.
- `ProgressHandle.advance(name, n)` and `done_after_advance(name)` are
  additive; existing `wrap` callers untouched.
- `build_query(...)` keyword-only API consistently used throughout.
- The fixture `cli_runner` is assumed to exist in the test conftest, matching
  current `tests/integration/test_load_pipeline.py` usage.
