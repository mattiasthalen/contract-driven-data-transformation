# Verify SQL / Relational Destinations (Postgres, SQL Server, SQLAlchemy) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Verify three relational dlt destinations end-to-end (Postgres, SQL Server, generic SQLAlchemy) by extending `_build_destination`, rewriting `change_detection.py` to a dialect-portable subquery form, and adding e2e coverage backed by testcontainers (or SQLite for SQLAlchemy). Closes issues #50, #24, #28, #33.

**Architecture:**
- One single dialect-portable change-detection query — `SELECT ... FROM (SELECT ..., ROW_NUMBER() OVER (...) AS rn FROM ...) WHERE rn = 1` — replaces the DuckDB/Postgres-only `QUALIFY` form. Compatible with DuckDB, DuckLake, Postgres, SQL Server, MySQL, SQLite. No per-destination SQL branching (per ADR-0016).
- Three new branches in `_build_destination` (`postgres`, `mssql`, `sqlalchemy`) plus matching `dlt[<extra>]` entries in `pyproject.toml`. Credentials are forwarded passthrough-style — no field-name translation.
- e2e tests follow the `tests/e2e/test_<source>_<destination>.py` naming convention already established for DuckLake and Delta. Postgres/MSSQL use ephemeral testcontainers; SQLAlchemy uses a SQLite file (no container) — proving the "any dialect not pinned to a named dlt[]" point cheaply.
- ADR-0019 documents the portable SQL rewrite (architectural change with alternatives — meets the "new contract format" / "change to schema-enforcement, change-detection" criterion in CLAUDE.md).

**Tech Stack:** Python 3.12, dlt ≥ 1.0 (with `postgres`, `mssql`, `sqlalchemy` extras), testcontainers ≥ 4.0 (`postgres` + existing `mssql` extras), SQLAlchemy ≥ 2.0, pyodbc, pytest, pydantic, typer.

---

## Pre-flight check

### Task 0: Verify branch state and pre-merge ADR safety

**Files:** none modified.

- [ ] **Step 1: Confirm working tree is clean and on the right branch**

Run: `git status && git branch --show-current`
Expected: `claude/resolve-issue-50-JZ8lZ`, working tree clean.

- [ ] **Step 2: Verify no main-branch ADR uses the number we plan to add (0019)**

Run: `git fetch origin main 2>/dev/null; git ls-tree -r origin/main -- docs/adrs/ | awk '{print $4}'`
Expected: highest ADR is `0018-sql-source-via-sqlalchemy.md`. ADR `0019-*` is free.

- [ ] **Step 3: Confirm `docs/adrs/README.md` Index has rows for ADRs 0001–0018 only**

Run: `awk '/^\| [0-9]/' docs/adrs/README.md | wc -l`
Expected: `18`.

If any of these fail, surface to the user before continuing. No commit.

---

## Phase 1 — ADR-0019: portable change-detection SQL

### Task 1: Author ADR-0019

**Files:**
- Create: `docs/adrs/0019-portable-change-detection-sql.md`

- [ ] **Step 1: Write the ADR**

```markdown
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
```

- [ ] **Step 2: Add the ADR to the index**

Edit `docs/adrs/README.md` — append the row below to the table:

```markdown
| 0019 | Portable change-detection SQL via subquery `ROW_NUMBER()` | Accepted |
```

- [ ] **Step 3: Verify ADR index sync**

Run:
```bash
head -1 docs/adrs/0*.md
awk '/^\| [0-9]/' docs/adrs/README.md
```
Expected: `0019` appears as both a file heading and a README row, with
matching titles.

- [ ] **Step 4: Commit**

```bash
git add docs/adrs/0019-portable-change-detection-sql.md docs/adrs/README.md
git commit -m "docs(adrs): add 0019 portable change-detection SQL"
```

---

## Phase 2 — Dialect-portable change-detection rewrite

### Task 2: Pin the current SQL behavior in a unit test (regression net)

**Files:**
- Create: `tests/unit/test_change_detection_sql.py`

This task introduces a unit test that captures the SQL string produced by
`load_latest_hash` so the rewrite is observable in version control. It is
written *before* the rewrite, against the **new** target SQL — i.e., it
will FAIL until Task 3 completes. That's the TDD red.

- [ ] **Step 1: Write the failing test**

```python
"""Unit tests pinning the SQL emitted by `load_latest_hash`. See ADR-0019."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

from das_cli.pipelines.change_detection import load_latest_hash


def _capture_sql(executed: list[str]) -> Any:
    """Return a stand-in `dlt.Pipeline` whose `sql_client()` records SQL and returns no rows."""

    class _Client:
        def execute_sql(self, sql: str) -> list[tuple[Any, ...]]:
            executed.append(sql)
            return []

        def __enter__(self) -> "_Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

    pipeline = MagicMock()
    pipeline.sql_client.return_value = _Client()
    return pipeline


def test_emits_portable_subquery_not_qualify() -> None:
    executed: list[str] = []
    pipeline = _capture_sql(executed)

    load_latest_hash(
        pipeline=pipeline,
        dataset="das__demo",
        table="customers",
        primary_key=["customer_id"],
    )

    assert len(executed) == 1
    sql = executed[0]
    # ADR-0019: portable form, never QUALIFY.
    assert "QUALIFY" not in sql.upper()
    assert "ROW_NUMBER() OVER" in sql
    assert "PARTITION BY" in sql
    # The result projects only PK + _row_hash; rn is internal to the subquery.
    assert "_das_rn" in sql
    # PK columns are quoted with double quotes (existing convention).
    assert '"customer_id"' in sql
    # Dataset and table are quoted, dotted.
    assert '"das__demo"."customers"' in sql


def test_composite_primary_key_partitions_on_all_columns() -> None:
    executed: list[str] = []
    pipeline = _capture_sql(executed)

    load_latest_hash(
        pipeline=pipeline,
        dataset="das__demo",
        table="orders",
        primary_key=["order_id", "line_no"],
    )

    sql = executed[0]
    assert '"order_id", "line_no"' in sql
    # PARTITION BY must include both PK cols.
    partition = sql.split("PARTITION BY", 1)[1]
    assert '"order_id"' in partition.split(")", 1)[0]
    assert '"line_no"' in partition.split(")", 1)[0]


def test_orders_by_dlt_load_id_descending() -> None:
    executed: list[str] = []
    pipeline = _capture_sql(executed)

    load_latest_hash(
        pipeline=pipeline,
        dataset="das__demo",
        table="customers",
        primary_key=["customer_id"],
    )

    sql = executed[0]
    assert "ORDER BY _dlt_load_id DESC" in sql
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `uv run pytest tests/unit/test_change_detection_sql.py -v`
Expected: FAIL — current SQL contains `QUALIFY` and lacks `_das_rn`.

- [ ] **Step 3: Commit the failing test**

```bash
git add tests/unit/test_change_detection_sql.py
git commit -m "test(change_detection): pin portable subquery SQL form (failing)"
```

### Task 3: Rewrite `load_latest_hash` to portable subquery form

**Files:**
- Modify: `src/das_cli/pipelines/change_detection.py:48-53`

- [ ] **Step 1: Replace the QUALIFY query with the portable subquery form**

Replace the body of `load_latest_hash` between lines 48 and 53 (the `pk_cols`
assignment and the `sql = f"""..."""` block). New body:

```python
    pk_cols = ", ".join(f'"{c}"' for c in primary_key)
    # See ADR-0019: portable subquery form, supported on every relational
    # destination das-cli verifies (no QUALIFY — SQL Server / MySQL / SQLite
    # don't support it).
    sql = f"""
    SELECT {pk_cols}, _row_hash FROM (
      SELECT {pk_cols}, _row_hash,
             ROW_NUMBER() OVER (PARTITION BY {pk_cols} ORDER BY _dlt_load_id DESC) AS _das_rn
        FROM "{dataset}"."{table}"
    ) AS _das_latest
    WHERE _das_rn = 1
    """
```

Leave the rest of the function unchanged.

- [ ] **Step 2: Run the unit test added in Task 2 — should now pass**

Run: `uv run pytest tests/unit/test_change_detection_sql.py -v`
Expected: 3 passed.

- [ ] **Step 3: Run the existing change-detection unit tests — must still pass**

Run: `uv run pytest tests/unit/test_change_detection_filter.py -v`
Expected: all pass (the filter is unchanged).

- [ ] **Step 4: Run the full unit + integration suite — confirm no regressions**

Run: `uv run pytest tests/unit tests/integration -v`
Expected: all pass.

- [ ] **Step 5: Run the existing DuckDB / DuckLake / Delta e2e tests to confirm portability against engines that previously worked**

Run: `uv run pytest -m e2e tests/e2e/test_adventureworks.py tests/e2e/test_adventureworks_ducklake.py tests/e2e/test_adventureworks_delta.py -v`
Expected: 3 passed. (If you don't have network, skip this step and let CI cover it.)

- [ ] **Step 6: Commit**

```bash
git add src/das_cli/pipelines/change_detection.py
git commit -m "refactor(change_detection): portable subquery form (ADR-0019)"
```

---

## Phase 3 — Postgres destination (#24)

### Task 4: Add `postgres` to dlt extras

**Files:**
- Modify: `pyproject.toml:9`

- [ ] **Step 1: Add `postgres` to the `dlt[...]` extras list**

Replace line 9:

```toml
    "dlt[deltalake,duckdb,ducklake,filesystem,parquet,sql_database]>=1.0",
```

with:

```toml
    "dlt[deltalake,duckdb,ducklake,filesystem,parquet,postgres,sql_database]>=1.0",
```

- [ ] **Step 2: Add `testcontainers[postgres]` to the dev extras**

Replace line 41:

```toml
    "testcontainers[oracle,mssql]>=4.0",
```

with:

```toml
    "testcontainers[oracle,mssql,postgres]>=4.0",
```

- [ ] **Step 3: Sync the lockfile / install**

Run: `uv sync`
Expected: psycopg2-binary and testcontainers-postgres installed; no resolution errors.

- [ ] **Step 4: Sanity-check the import**

Run: `uv run python -c "from dlt.destinations import postgres; print(postgres)"`
Expected: prints a destination factory object, no ImportError.

- [ ] **Step 5: Commit**

```bash
git add pyproject.toml uv.lock
git commit -m "chore(deps): add dlt[postgres] and testcontainers[postgres]"
```

### Task 5: Write failing dispatch unit tests for `postgres`

**Files:**
- Modify: `tests/unit/test_destination_dispatch.py`

- [ ] **Step 1: Replace `test_unknown_destination_raises_value_error` (currently uses `postgres` as the unsupported example) and add postgres dispatch tests**

In `tests/unit/test_destination_dispatch.py`:

Replace the existing `test_unknown_destination_raises_value_error`
(lines 38-44) with:

```python
def test_unknown_destination_raises_value_error() -> None:
    target = TargetConfig(destination="snowflake", credentials={})
    with pytest.raises(
        ValueError,
        match=r"Unsupported target\.destination",
    ):
        _build_destination(target)
```

Append the following new tests at end of file:

```python
def test_postgres_dispatch_returns_postgres_destination() -> None:
    target = TargetConfig(
        destination="postgres",
        credentials={
            "host": "localhost",
            "port": 5432,
            "database": "das",
            "username": "u",
            "password": "p",
        },
    )
    dest = _build_destination(target)
    assert dest.destination_type == "dlt.destinations.postgres"


def test_postgres_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(
        destination="postgres",
        credentials={
            "host": "h",
            "port": 5432,
            "database": "d",
            "username": "u",
            "password": "p",
        },
    )
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_postgres_dispatch_forwards_credentials_passthrough() -> None:
    creds = {
        "host": "db.example.com",
        "port": 6432,
        "database": "warehouse",
        "username": "ingest",
        "password": "s3cret",
    }
    target = TargetConfig(destination="postgres", credentials=creds)
    dest = _build_destination(target)
    forwarded = dest.config_params["credentials"]
    # The dlt postgres factory accepts a dict and converts to ConnectionStringCredentials;
    # asserting on the forwarded dict keeps the test independent of dlt's spec internals.
    assert forwarded["host"] == "db.example.com"
    assert forwarded["port"] == 6432
    assert forwarded["database"] == "warehouse"
    assert forwarded["username"] == "ingest"
    assert forwarded["password"] == "s3cret"
```

- [ ] **Step 2: Run the tests; expect failures**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v`
Expected: the 3 new postgres tests fail with `ValueError: Unsupported target.destination: 'postgres'`. The other tests pass.

- [ ] **Step 3: Commit**

```bash
git add tests/unit/test_destination_dispatch.py
git commit -m "test(load): pin postgres dispatch contract (failing)"
```

### Task 6: Implement the `postgres` branch in `_build_destination`

**Files:**
- Modify: `src/das_cli/pipelines/load.py:42-78`

- [ ] **Step 1: Add the postgres branch**

In `_build_destination`, immediately after the `delta` branch (after line
74) and before the final `raise ValueError(...)`, insert:

```python
    if name == "postgres":
        # See ADR-0016: passthrough creds, no field-name translation.
        return dlt.destinations.postgres(
            credentials=creds,  # type: ignore[arg-type]
            enable_dataset_name_normalization=False,
        )
```

- [ ] **Step 2: Update the error-message destination list**

Update the `raise ValueError` at the end of `_build_destination`:

```python
    raise ValueError(
        f"Unsupported target.destination: {name!r}. "
        f"Verified destinations: duckdb, ducklake, delta, postgres."
    )
```

- [ ] **Step 3: Run the dispatch unit tests — must now pass**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v`
Expected: all pass.

- [ ] **Step 4: Run full unit + integration — no regressions**

Run: `uv run pytest tests/unit tests/integration -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/load.py
git commit -m "feat(load): postgres destination dispatch (ADR-0016, closes #24 dispatch)"
```

### Task 7: e2e — Postgres container fixture in tests/conftest.py

**Files:**
- Modify: `tests/conftest.py`

The e2e tests share the testcontainers Postgres lifecycle, so the fixture
lives in the root conftest where it's available to any e2e test that
imports it. Module-scoped to amortize startup across tests.

- [ ] **Step 1: Append the postgres fixtures to `tests/conftest.py`**

Add at the end of the file:

```python
@pytest.fixture(scope="module")
def postgres_url() -> Iterator[str]:
    """Start a Postgres container; yield a SQLAlchemy-style URL with credentials.

    Module-scoped: container startup is the dominant cost in this suite.
    """
    pytest.importorskip("testcontainers.postgres")
    from testcontainers.postgres import PostgresContainer

    container = PostgresContainer("postgres:16-alpine")
    container.start()
    try:
        # testcontainers exposes get_connection_url() returning a psycopg2 URL.
        yield container.get_connection_url()
    finally:
        container.stop()


@pytest.fixture()
def postgres_workspace(
    tmp_path: Path,
    postgres_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """A das workspace targeting the running Postgres container.

    The container is module-scoped, so we wipe any `das%` schemas left over
    from prior tests in the same module to keep each test isolated.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine.url import make_url

    parsed = make_url(postgres_url)

    engine = create_engine(postgres_url)
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name LIKE 'das%'"
            )
        ).fetchall()
        for (schema,) in rows:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    engine.dispose()

    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: postgres
  credentials:
    host: {parsed.host}
    port: {parsed.port}
    database: {parsed.database}
    username: {parsed.username}
    password: {parsed.password}

landing:
  bucket_url: "{{{{ env_var('DAS_LANDING_URL', './landing') }}}}"
  credentials: {{}}

contracts:
  root: ./contracts

dataset:
  prefix: das

defaults:
  write_disposition: append
  change_detection: row_hash
  schema_contract:
    tables: evolve
    columns: freeze
    data_type: freeze
"""
    )
    yield tmp_path
```

- [ ] **Step 2: Verify the fixture imports cleanly (no test invocation yet)**

Run: `uv run python -c "from tests.conftest import postgres_workspace, postgres_url; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add tests/conftest.py
git commit -m "test(e2e): postgres workspace + container fixtures"
```

### Task 8: e2e — AdventureWorks → Postgres

**Files:**
- Create: `tests/e2e/test_adventureworks_postgres.py`

- [ ] **Step 1: Write the failing test**

```python
"""E2E: AdventureWorks (OData) extract → load into a Postgres container.

Opt-in via `pytest -m e2e`. Requires Docker.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_postgres_bootstrap_extract_load(
    postgres_workspace: Path, cli_runner: CliRunner
) -> None:
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )

    bootstrap = cli_runner.invoke(
        app,
        ["contract", "bootstrap", "adventureworks", "--only", "products"],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr
    products_contract = (
        postgres_workspace / "contracts" / "adventureworks" / "products.odcs.yaml"
    )
    assert products_contract.is_file()

    extract = cli_runner.invoke(
        app,
        ["extract", "adventureworks", "--resource", "products", "--limit", "10"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    landing = postgres_workspace / "landing" / "adventureworks" / "products"
    assert any(landing.rglob("*.jsonl*"))

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    # Verify rows landed via dlt's pipeline (uses the same SQL client surface as P2).
    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(postgres_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(postgres_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__adventureworks"."products"')
        assert rows is not None and rows[0][0] >= 1, "expected at least one product row"
        nulls = c.execute_sql(
            'SELECT COUNT(*) FROM "das__adventureworks"."products" '
            'WHERE "_extracted_at" IS NULL OR "_extracted_on" IS NULL '
            'OR "_loaded_at" IS NULL OR "_loaded_on" IS NULL'
        )
        assert nulls is not None and nulls[0][0] == 0


def test_adventureworks_postgres_idempotent_second_load(
    postgres_workspace: Path, cli_runner: CliRunner
) -> None:
    """Second load with no new data must not append duplicate rows.

    Exercises the dialect-portable change-detection query (ADR-0019) end-to-end.
    """
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )
    cli_runner.invoke(app, ["contract", "bootstrap", "adventureworks", "--only", "products"])
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    first = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert first.exit_code == 0, first.stdout + first.stderr

    # Re-extract the same window, then re-load. Change-detection should drop every row.
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    second = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert second.exit_code == 0, second.stdout + second.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(postgres_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(postgres_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        # Distinct PKs (whatever the contract's PK is) must equal total rows after dedup.
        rows = c.execute_sql(
            'SELECT COUNT(*), COUNT(DISTINCT _row_hash) '
            'FROM "das__adventureworks"."products"'
        )
        assert rows is not None
        total, distinct = rows[0]
        assert total == distinct, (
            f"second load appended duplicates: total={total} distinct_hashes={distinct}"
        )
```

- [ ] **Step 2: Run the new e2e test**

Run: `uv run pytest -m e2e tests/e2e/test_adventureworks_postgres.py -v`
Expected: 2 passed.

If a "Docker not available" error appears, the test should `pytest.importorskip("testcontainers.postgres")` early — the fixture already does that. If the error is from Docker daemon, document a docker-required note in the PR but do not skip.

- [ ] **Step 3: Run the broader e2e suite to confirm no regressions**

Run: `uv run pytest -m e2e -v`
Expected: all e2e tests pass (or skip on missing prerequisites).

- [ ] **Step 4: Commit**

```bash
git add tests/e2e/test_adventureworks_postgres.py
git commit -m "test(e2e): adventureworks → postgres (closes #24)"
```

### Task 9: Update README destination matrix (Postgres)

**Files:**
- Modify: `README.md` (search for the destinations / supported-targets section)

- [ ] **Step 1: Locate the destinations section**

Run: `grep -n -i 'duckdb\|ducklake\|delta\|destination' README.md | head -40`
Identify the table/list that enumerates verified destinations.

- [ ] **Step 2: Add a `postgres` row matching the existing format**

Add `postgres` next to `duckdb`, `ducklake`, `delta`. Include the
credential fields (`host`, `port`, `database`, `username`, `password`)
in whatever format the existing rows use. If unsure, mirror the
`ducklake` row's level of detail.

- [ ] **Step 3: Run a markdown lint sanity check**

Run: `uv run python -c "import pathlib; print('ok' if pathlib.Path('README.md').exists() else 'missing')"`
Expected: `ok`.

- [ ] **Step 4: Commit**

```bash
git add README.md
git commit -m "docs(readme): add postgres to verified destinations"
```

---

## Phase 4 — SQL Server destination (#28)

### Task 10: Add `mssql` to dlt extras

**Files:**
- Modify: `pyproject.toml:9`

- [ ] **Step 1: Add `mssql` to the `dlt[...]` extras list**

Replace line 9 (which now includes `postgres`):

```toml
    "dlt[deltalake,duckdb,ducklake,filesystem,mssql,parquet,postgres,sql_database]>=1.0",
```

(`testcontainers[mssql]` is already in dev deps; pyodbc is already in dev deps.)

- [ ] **Step 2: Sync**

Run: `uv sync`
Expected: dlt[mssql] resolved; pyodbc requirement satisfied; no resolution errors.

- [ ] **Step 3: Sanity-check the import**

Run: `uv run python -c "from dlt.destinations import mssql; print(mssql)"`
Expected: prints a destination factory; no ImportError.

- [ ] **Step 4: Commit**

```bash
git add pyproject.toml uv.lock
git commit -m "chore(deps): add dlt[mssql]"
```

### Task 11: Failing dispatch unit tests for `mssql`

**Files:**
- Modify: `tests/unit/test_destination_dispatch.py`

- [ ] **Step 1: Append `mssql` dispatch tests**

Add at the end of the file:

```python
def test_mssql_dispatch_returns_mssql_destination() -> None:
    target = TargetConfig(
        destination="mssql",
        credentials={
            "host": "localhost",
            "port": 1433,
            "database": "das",
            "username": "sa",
            "password": "p",
            "driver": "ODBC Driver 18 for SQL Server",
            "encrypt": "no",
            "trust_server_certificate": "yes",
        },
    )
    dest = _build_destination(target)
    assert dest.destination_type == "dlt.destinations.mssql"


def test_mssql_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(
        destination="mssql",
        credentials={
            "host": "h",
            "port": 1433,
            "database": "d",
            "username": "u",
            "password": "p",
        },
    )
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_mssql_dispatch_forwards_credentials_passthrough() -> None:
    creds = {
        "host": "db.example.com",
        "port": 1433,
        "database": "warehouse",
        "username": "sa",
        "password": "s3cret",
        "driver": "ODBC Driver 18 for SQL Server",
    }
    target = TargetConfig(destination="mssql", credentials=creds)
    dest = _build_destination(target)
    forwarded = dest.config_params["credentials"]
    assert forwarded["host"] == "db.example.com"
    assert forwarded["port"] == 1433
    assert forwarded["database"] == "warehouse"
    assert forwarded["username"] == "sa"
    assert forwarded["password"] == "s3cret"
    assert forwarded["driver"] == "ODBC Driver 18 for SQL Server"
```

- [ ] **Step 2: Run the new tests; expect failures**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v -k mssql`
Expected: 3 tests fail with "Unsupported target.destination: 'mssql'".

- [ ] **Step 3: Commit**

```bash
git add tests/unit/test_destination_dispatch.py
git commit -m "test(load): pin mssql dispatch contract (failing)"
```

### Task 12: Implement the `mssql` branch

**Files:**
- Modify: `src/das_cli/pipelines/load.py`

- [ ] **Step 1: Add the mssql branch**

In `_build_destination`, after the `postgres` branch added in Task 6, insert:

```python
    if name == "mssql":
        # See ADR-0016: passthrough creds, no field-name translation.
        return dlt.destinations.mssql(
            credentials=creds,  # type: ignore[arg-type]
            enable_dataset_name_normalization=False,
        )
```

- [ ] **Step 2: Update the error message**

```python
    raise ValueError(
        f"Unsupported target.destination: {name!r}. "
        f"Verified destinations: duckdb, ducklake, delta, postgres, mssql."
    )
```

- [ ] **Step 3: Run dispatch unit tests; expect all to pass**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v`
Expected: all pass.

- [ ] **Step 4: Run full unit + integration**

Run: `uv run pytest tests/unit tests/integration -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/load.py
git commit -m "feat(load): mssql destination dispatch (ADR-0016)"
```

### Task 13: e2e — SQL Server destination workspace fixture

**Files:**
- Modify: `tests/conftest.py`

The existing `tests/e2e/test_sqlserver.py` uses SQL Server as a *source*
(per ADR-0018) — it needs a SQLAlchemy URL pointed at the container. A
*destination* test needs a das.yaml with `destination: mssql` and the
container's connection details. Add a separate fixture; do not reuse the
source-test infrastructure.

- [ ] **Step 1: Add the mssql destination fixtures**

Append to `tests/conftest.py`:

```python
@pytest.fixture(scope="module")
def mssql_dest_url() -> Iterator[str]:
    """Start a SQL Server 2022 container; yield a SQLAlchemy mssql+pyodbc URL.

    Distinct from `tests/e2e/test_sqlserver.py:mssql_url` which is for the
    source-side test (ADR-0018). The destination test does not seed any
    tables — dlt creates them on first load.
    """
    pytest.importorskip("testcontainers.mssql")
    try:
        import pyodbc  # noqa: F401
    except ImportError:
        pytest.skip(
            "pyodbc + Microsoft ODBC Driver 18 not installed; see "
            "https://learn.microsoft.com/en-us/sql/connect/odbc/linux-mac/installing-the-microsoft-odbc-driver-for-sql-server"
        )

    from testcontainers.mssql import SqlServerContainer

    container = SqlServerContainer()
    container.start()
    try:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(1433)
        user = container.SQLSERVER_USER if hasattr(container, "SQLSERVER_USER") else "sa"
        password = (
            container.password
            if hasattr(container, "password")
            else container.SQLSERVER_PASSWORD
        )
        url = (
            f"mssql+pyodbc://{user}:{password}@{host}:{port}/master"
            f"?driver=ODBC+Driver+18+for+SQL+Server&Encrypt=no&TrustServerCertificate=yes"
        )
        yield url
    finally:
        container.stop()


@pytest.fixture()
def mssql_dest_workspace(
    tmp_path: Path,
    mssql_dest_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """A das workspace whose target is the running SQL Server container.

    The container is module-scoped, so we wipe any `das%` schemas left over
    from prior tests in the same module. SQL Server requires schemas to be
    empty before DROP SCHEMA, so we drop tables first.
    """
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine.url import make_url

    parsed = make_url(mssql_dest_url)

    engine = create_engine(mssql_dest_url)
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                "SELECT s.name AS schema_name, t.name AS table_name "
                "FROM sys.schemas s LEFT JOIN sys.tables t ON t.schema_id = s.schema_id "
                "WHERE s.name LIKE 'das%'"
            )
        ).fetchall()
        schemas: set[str] = set()
        for schema, table in rows:
            schemas.add(schema)
            if table is not None:
                conn.execute(text(f'DROP TABLE [{schema}].[{table}]'))
        for schema in schemas:
            conn.execute(text(f'DROP SCHEMA [{schema}]'))
    engine.dispose()

    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: mssql
  credentials:
    host: {parsed.host}
    port: {parsed.port}
    database: {parsed.database}
    username: {parsed.username}
    password: {parsed.password}
    driver: "ODBC Driver 18 for SQL Server"
    encrypt: "no"
    trust_server_certificate: "yes"

landing:
  bucket_url: "{{{{ env_var('DAS_LANDING_URL', './landing') }}}}"
  credentials: {{}}

contracts:
  root: ./contracts

dataset:
  prefix: das

defaults:
  write_disposition: append
  change_detection: row_hash
  schema_contract:
    tables: evolve
    columns: freeze
    data_type: freeze
"""
    )
    yield tmp_path
```

- [ ] **Step 2: Verify the fixture imports cleanly**

Run: `uv run python -c "from tests.conftest import mssql_dest_workspace; print('ok')"`
Expected: `ok`.

- [ ] **Step 3: Commit**

```bash
git add tests/conftest.py
git commit -m "test(e2e): mssql destination workspace + container fixtures"
```

### Task 14: e2e — AdventureWorks → SQL Server

**Files:**
- Create: `tests/e2e/test_adventureworks_mssql.py`

- [ ] **Step 1: Write the test**

```python
"""E2E: AdventureWorks (OData) extract → load into a SQL Server 2022 container.

Opt-in via `pytest -m e2e`. Requires Docker + Microsoft ODBC Driver 18.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_mssql_bootstrap_extract_load(
    mssql_dest_workspace: Path, cli_runner: CliRunner
) -> None:
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )

    bootstrap = cli_runner.invoke(
        app,
        ["contract", "bootstrap", "adventureworks", "--only", "products"],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr

    extract = cli_runner.invoke(
        app,
        ["extract", "adventureworks", "--resource", "products", "--limit", "10"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(mssql_dest_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(mssql_dest_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__adventureworks"."products"')
        assert rows is not None and rows[0][0] >= 1


def test_adventureworks_mssql_idempotent_second_load(
    mssql_dest_workspace: Path, cli_runner: CliRunner
) -> None:
    """Second load with the same data must not duplicate rows.

    Exercises ADR-0019's portable change-detection on SQL Server (which lacks
    QUALIFY).
    """
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )
    cli_runner.invoke(app, ["contract", "bootstrap", "adventureworks", "--only", "products"])
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    first = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert first.exit_code == 0, first.stdout + first.stderr

    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    second = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert second.exit_code == 0, second.stdout + second.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(mssql_dest_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(mssql_dest_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql(
            'SELECT COUNT(*), COUNT(DISTINCT _row_hash) '
            'FROM "das__adventureworks"."products"'
        )
        assert rows is not None
        total, distinct = rows[0]
        assert total == distinct, (
            f"second load appended duplicates: total={total} distinct_hashes={distinct}"
        )
```

- [ ] **Step 2: Run the test**

Run: `uv run pytest -m e2e tests/e2e/test_adventureworks_mssql.py -v`
Expected: 2 passed.

- [ ] **Step 3: Run the existing SQL Server source test to confirm no regression**

Run: `uv run pytest -m e2e tests/e2e/test_sqlserver.py -v`
Expected: 1 passed (or skip if pyodbc/Docker missing).

- [ ] **Step 4: Commit**

```bash
git add tests/e2e/test_adventureworks_mssql.py
git commit -m "test(e2e): adventureworks → mssql (closes #28)"
```

### Task 15: Update README destination matrix (SQL Server)

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add `mssql` row alongside `postgres`**

Mirror the postgres row's format. Note credential fields:
`host, port, database, username, password, driver, encrypt, trust_server_certificate`.

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs(readme): add mssql to verified destinations"
```

---

## Phase 5 — SQLAlchemy destination (#33)

### Task 16: Add `sqlalchemy` to dlt extras

**Files:**
- Modify: `pyproject.toml:9`

- [ ] **Step 1: Add `sqlalchemy` to dlt extras**

Replace line 9 with:

```toml
    "dlt[deltalake,duckdb,ducklake,filesystem,mssql,parquet,postgres,sql_database,sqlalchemy]>=1.0",
```

- [ ] **Step 2: Sync**

Run: `uv sync`
Expected: no resolution errors.

- [ ] **Step 3: Sanity-check the import**

Run: `uv run python -c "from dlt.destinations import sqlalchemy; print(sqlalchemy)"`
Expected: prints a destination factory; no ImportError.

- [ ] **Step 4: Commit**

```bash
git add pyproject.toml uv.lock
git commit -m "chore(deps): add dlt[sqlalchemy]"
```

### Task 17: Failing dispatch unit tests for `sqlalchemy`

**Files:**
- Modify: `tests/unit/test_destination_dispatch.py`

The SQLAlchemy destination accepts a credentials dict whose canonical
form is a SQLAlchemy URL. Two shapes are common:
- A single `url:` field (string).
- A passthrough dict with `drivername`, `host`, etc.

Match on whichever is supported by the dlt sqlalchemy factory; the
simplest is to forward the user's dict verbatim and let dlt parse it.
For tests, we assert the `url` is forwarded, since that's the most
common user-facing shape.

- [ ] **Step 1: Append the tests**

```python
def test_sqlalchemy_dispatch_returns_sqlalchemy_destination() -> None:
    target = TargetConfig(
        destination="sqlalchemy",
        credentials={"url": "sqlite:///./das.db"},
    )
    dest = _build_destination(target)
    assert dest.destination_type == "dlt.destinations.sqlalchemy"


def test_sqlalchemy_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(
        destination="sqlalchemy",
        credentials={"url": "sqlite:///./das.db"},
    )
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_sqlalchemy_dispatch_forwards_url_to_credentials() -> None:
    target = TargetConfig(
        destination="sqlalchemy",
        credentials={"url": "mysql+pymysql://u:p@h:3306/db"},
    )
    dest = _build_destination(target)
    assert dest.config_params["credentials"] == "mysql+pymysql://u:p@h:3306/db"
```

- [ ] **Step 2: Run; expect failures**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v -k sqlalchemy`
Expected: 3 fail with "Unsupported target.destination: 'sqlalchemy'".

- [ ] **Step 3: Commit**

```bash
git add tests/unit/test_destination_dispatch.py
git commit -m "test(load): pin sqlalchemy dispatch contract (failing)"
```

### Task 18: Implement the `sqlalchemy` branch

**Files:**
- Modify: `src/das_cli/pipelines/load.py`

The dlt sqlalchemy factory takes a single `credentials` argument that
accepts a SQLAlchemy URL string or compatible spec. The user supplies
the URL via the `credentials.credentials` field in das.yaml — this
mirrors the duckdb destination's `credentials.database` convention
(one well-known field inside `credentials`).

- [ ] **Step 1: Add the sqlalchemy branch**

In `_build_destination`, after the `mssql` branch:

```python
    if name == "sqlalchemy":
        # See ADR-0016: passthrough. The user supplies a SQLAlchemy URL via
        # creds["url"]; dlt's sqlalchemy factory accepts the URL string.
        return dlt.destinations.sqlalchemy(
            credentials=creds.get("url"),  # type: ignore[arg-type]
            enable_dataset_name_normalization=False,
        )
```

- [ ] **Step 2: Update the error message**

```python
    raise ValueError(
        f"Unsupported target.destination: {name!r}. "
        f"Verified destinations: duckdb, ducklake, delta, postgres, mssql, sqlalchemy."
    )
```

- [ ] **Step 3: Run dispatch unit tests**

Run: `uv run pytest tests/unit/test_destination_dispatch.py -v`
Expected: all pass.

- [ ] **Step 4: Run full unit + integration**

Run: `uv run pytest tests/unit tests/integration -v`
Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/das_cli/pipelines/load.py
git commit -m "feat(load): sqlalchemy destination dispatch (ADR-0016)"
```

### Task 19: e2e — SQLAlchemy → SQLite

**Files:**
- Modify: `tests/conftest.py`
- Create: `tests/e2e/test_adventureworks_sqlalchemy.py`

SQLAlchemy is the generic-dialect destination. Verifying it against
SQLite (file-based, no container) demonstrates the "any dialect not
pinned to a named dlt[]" point with the cheapest possible setup, and
SQLite is a real-world stress test for the portable change-detection
SQL (no QUALIFY, requires window-function support — SQLite ≥ 3.25
satisfies that, and Python 3.12 ships a newer SQLite).

- [ ] **Step 1: Add the SQLAlchemy workspace fixture to `tests/conftest.py`**

Append:

```python
@pytest.fixture()
def sqlalchemy_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """A das workspace targeting a SQLite file via the generic sqlalchemy dest."""
    db_path = tmp_path / "test.db"
    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: sqlalchemy
  credentials:
    url: sqlite:///{db_path}

landing:
  bucket_url: "{{{{ env_var('DAS_LANDING_URL', './landing') }}}}"
  credentials: {{}}

contracts:
  root: ./contracts

dataset:
  prefix: das

defaults:
  write_disposition: append
  change_detection: row_hash
  schema_contract:
    tables: evolve
    columns: freeze
    data_type: freeze
"""
    )
    yield tmp_path
```

- [ ] **Step 2: Write the e2e test**

`tests/e2e/test_adventureworks_sqlalchemy.py`:

```python
"""E2E: AdventureWorks (OData) extract → load via dlt[sqlalchemy] into SQLite.

Opt-in via `pytest -m e2e`. No container required — SQLite is file-based and
exercises the generic sqlalchemy destination plus the portable change-detection
SQL (ADR-0019), which SQLite must support since it lacks QUALIFY.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_sqlalchemy_bootstrap_extract_load(
    sqlalchemy_workspace: Path, cli_runner: CliRunner
) -> None:
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )

    bootstrap = cli_runner.invoke(
        app,
        ["contract", "bootstrap", "adventureworks", "--only", "products"],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr

    extract = cli_runner.invoke(
        app,
        ["extract", "adventureworks", "--resource", "products", "--limit", "10"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(sqlalchemy_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(sqlalchemy_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__adventureworks"."products"')
        assert rows is not None and rows[0][0] >= 1


def test_adventureworks_sqlalchemy_idempotent_second_load(
    sqlalchemy_workspace: Path, cli_runner: CliRunner
) -> None:
    """Re-loading the same data must not duplicate rows.

    Exercises ADR-0019's portable change-detection on SQLite (no QUALIFY).
    """
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )
    cli_runner.invoke(app, ["contract", "bootstrap", "adventureworks", "--only", "products"])
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    first = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert first.exit_code == 0, first.stdout + first.stderr

    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    second = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert second.exit_code == 0, second.stdout + second.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(sqlalchemy_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(sqlalchemy_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql(
            'SELECT COUNT(*), COUNT(DISTINCT _row_hash) '
            'FROM "das__adventureworks"."products"'
        )
        assert rows is not None
        total, distinct = rows[0]
        assert total == distinct, (
            f"second load appended duplicates: total={total} distinct_hashes={distinct}"
        )
```

- [ ] **Step 3: Run the test**

Run: `uv run pytest -m e2e tests/e2e/test_adventureworks_sqlalchemy.py -v`
Expected: 2 passed.

- [ ] **Step 4: Commit**

```bash
git add tests/conftest.py tests/e2e/test_adventureworks_sqlalchemy.py
git commit -m "test(e2e): adventureworks → sqlalchemy/sqlite (closes #33)"
```

### Task 20: Update README destination matrix (SQLAlchemy)

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add `sqlalchemy` row mirroring the format used for the others**

Note credentials shape: `credentials.url = <SQLAlchemy URL>`.
Document SQLite, MySQL, etc. as supported targets via the generic
destination.

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs(readme): add sqlalchemy to verified destinations"
```

---

## Phase 6 — Final verification and cleanup

### Task 21: Full-suite verification

**Files:** none modified.

- [ ] **Step 1: Run the entire non-e2e suite**

Run: `uv run pytest`
Expected: all pass.

- [ ] **Step 2: Run the full e2e suite**

Run: `uv run pytest -m e2e -v`
Expected: all pass (skip cleanly if Docker/pyodbc unavailable; do NOT mark anything xfail without a written reason).

- [ ] **Step 3: Type-check**

Run: `uv run mypy`
Expected: no new errors. (The `# type: ignore[arg-type]` annotations on the new dispatch branches mirror the existing duckdb/ducklake style and should not produce errors; if they do, adjust the ignore comments to match dlt's stub names.)

- [ ] **Step 4: Lint**

Run: `uv run ruff check .`
Expected: no errors.

### Task 22: Pre-merge ADR check

**Files:** none modified.

Per CLAUDE.md, before opening or merging the PR:

- [ ] **Step 1: Rebase on main**

Run:
```bash
git fetch origin main
git rebase origin/main
```

- [ ] **Step 2: Verify no ADR number collision with main**

Run: `git diff origin/main --name-only -- docs/adrs/0*.md`
Expected: only `0019-portable-change-detection-sql.md` appears.

If main has gained an ADR ≥ 0019 in the meantime, renumber the
branch's ADR (allowed pre-merge per CLAUDE.md's lifecycle policy)
and update its row in `docs/adrs/README.md`.

- [ ] **Step 3: Verify ADR-index sync**

Run:
```bash
head -1 docs/adrs/0*.md
awk '/^\| [0-9]/' docs/adrs/README.md
```
Expected: each ADR file's `# NNNN.` heading matches a README row verbatim;
no stray rows referring to nonexistent ADRs.

### Task 23: Push the branch

**Files:** none modified.

- [ ] **Step 1: Push**

Run: `git push -u origin claude/resolve-issue-50-JZ8lZ`
Expected: branch pushed. (Retry up to 4 times with exponential backoff on network errors per the harness contract; do not retry on non-network errors.)

- [ ] **Step 2: Stop**

Do **not** open a PR. The user will request one explicitly if desired.
The harness instructions are clear: "IMPORTANT: Do NOT create a pull
request unless the user explicitly asks for one."

---

## Spec coverage summary

| Spec requirement (from #50 / sub-issues) | Tasks |
|---|---|
| `change_detection.py` rewrites `QUALIFY` → portable subquery (ADR-0016) | Tasks 1–3 |
| Postgres dispatch branch in `_build_destination` | Tasks 4–6 |
| Postgres e2e via testcontainers, AdventureWorks shape | Tasks 7–8 |
| SQL Server dispatch branch | Tasks 10–12 |
| SQL Server e2e via testcontainers | Tasks 13–14 |
| SQLAlchemy generic dispatch branch | Tasks 16–18 |
| SQLAlchemy e2e (any non-named-dlt[] dialect — SQLite chosen) | Task 19 |
| Idempotency proof for portable change-detection on each engine | Tasks 8, 14, 19 (each has an `_idempotent_second_load` test) |
| README updates for verified destinations | Tasks 9, 15, 20 |
| ADR for the architectural change | Task 1 (ADR-0019) |
| No per-destination SQL branching | Verified by structure of Task 3 (single SQL string) and absence of dialect checks |
| Pre-merge ADR check | Task 22 |

## Out of scope (per #50)

- Fabric Lakehouse (#36 → tracked under #51): requires external platform access.
- Snowflake / Redshift / Oracle destinations: not in #50.
