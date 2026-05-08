"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

if TYPE_CHECKING:
    import dlt


@pytest.fixture()
def cli_runner() -> CliRunner:
    """Typer's testing runner; invokes `das` commands in-process."""
    return CliRunner()


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A real DAS workspace in a tmp dir, env vars set, cwd switched."""
    target = tmp_path / "test.duckdb"
    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_TARGET_DB", str(target))
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    yield tmp_path


@pytest.fixture()
def ducklake_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A das workspace targeting a local DuckLake. Same shape as `workspace`."""
    catalog = tmp_path / "test.ducklake"
    storage = tmp_path / "ducklake_data"
    landing = tmp_path / "landing"
    storage.mkdir()
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: ducklake
  credentials:
    catalog: {catalog}
    storage: {storage}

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


@pytest.fixture()
def delta_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A das workspace targeting a local Delta destination. Same shape as `workspace`."""
    bucket_url = tmp_path / "das_delta"
    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: delta
  credentials:
    bucket_url: {bucket_url}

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


def ducklake_reader_pipeline(
    workspace: Path,
    *,
    pipeline_name: str = "das_load_read",
) -> dlt.Pipeline:
    """A reader dlt pipeline pointed at the workspace's DuckLake.

    Used by integration and e2e tests to query loaded data via `sql_client()`.
    The default pipeline_name is distinct from the writer's `das_load` so the
    reader doesn't collide with writer state.
    """
    import dlt

    return dlt.pipeline(
        pipeline_name=pipeline_name,
        destination=dlt.destinations.ducklake(
            credentials={  # type: ignore[arg-type]
                "catalog": f"duckdb:///{workspace / 'test.ducklake'}",
                "storage": str(workspace / "ducklake_data"),
            },
            enable_dataset_name_normalization=False,
        ),
        pipelines_dir=str(workspace / ".dlt" / pipeline_name),
    )


def delta_reader_pipeline(workspace: Path) -> dlt.Pipeline:
    """A reader dlt pipeline pointed at the workspace's Delta tables.

    Unlike DuckLake (where the catalog drives table discovery), dlt's
    filesystem `sql_client()` discovers tables from the pipeline's stored
    schema state. The reader therefore must share `pipeline_name` and
    `pipelines_dir` with the writer (`das_load` / `.dlt/pipelines`, see
    `pipelines/load.py:run_load`). It is read-only — only `sql_client()`
    is used — so no writer-state collision occurs. See ADR-0017.
    """
    import dlt

    return dlt.pipeline(
        pipeline_name="das_load",
        destination=dlt.destinations.filesystem(
            bucket_url=str(workspace / "das_delta"),
            enable_dataset_name_normalization=False,
        ),
        pipelines_dir=str(workspace / ".dlt" / "pipelines"),
    )


@pytest.fixture()
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"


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
