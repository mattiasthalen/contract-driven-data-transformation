"""Shared pytest fixtures."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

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


@pytest.fixture(scope="session")
def _mssql_container() -> Iterator[Any]:
    """Session-scoped MSSQL container. See ADR-0017.

    Skips cleanly when Docker, testcontainers, pyodbc, or msodbcsql18
    is unavailable — contributors who don't run mssql tests are unaffected.
    """
    try:
        import pyodbc
    except ImportError:
        pytest.skip("pyodbc not installed")
    if not any("ODBC Driver 1" in d for d in pyodbc.drivers()):
        pytest.skip("Microsoft ODBC Driver 17/18 for SQL Server not installed")
    try:
        from testcontainers.mssql import SqlServerContainer
    except ImportError:
        pytest.skip("testcontainers[mssql] not installed")

    container = SqlServerContainer("mcr.microsoft.com/mssql/server:2022-latest")
    try:
        container.start()
    except Exception as exc:  # — Docker daemon down, network failure, etc.
        pytest.skip(f"could not start MSSQL container: {exc}")
    try:
        yield container
    finally:
        container.stop()


@pytest.fixture()
def mssql_workspace(
    _mssql_container: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """A das workspace targeting a fresh database in the session MSSQL container."""
    import pyodbc

    host = _mssql_container.get_container_host_ip()
    port = int(_mssql_container.get_exposed_port(1433))
    sa_pass = _mssql_container.password
    db_name = f"das_test_{uuid.uuid4().hex[:8]}"

    admin_dsn = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={host},{port};"
        f"UID=SA;PWD={sa_pass};Encrypt=yes;TrustServerCertificate=yes"
    )
    conn = pyodbc.connect(admin_dsn, autocommit=True)
    try:
        conn.execute(f"CREATE DATABASE [{db_name}]")
    finally:
        conn.close()

    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text(
        f"""\
target:
  destination: mssql
  credentials:
    drivername: mssql
    host: {host}
    port: {port}
    database: {db_name}
    username: SA
    password: {sa_pass}
    query:
      driver: "ODBC Driver 18 for SQL Server"
      TrustServerCertificate: "yes"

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
    try:
        yield tmp_path
    finally:
        admin = pyodbc.connect(admin_dsn, autocommit=True)
        try:
            admin.execute(f"ALTER DATABASE [{db_name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            admin.execute(f"DROP DATABASE [{db_name}]")
        finally:
            admin.close()


def mssql_reader_pipeline(
    workspace: Path,
    *,
    pipeline_name: str = "das_load_read",
) -> dlt.Pipeline:
    """A reader dlt pipeline pointed at the workspace's MSSQL database. See ADR-0017."""
    import dlt
    import yaml

    cfg = yaml.safe_load((workspace / "das.yaml").read_text())
    return dlt.pipeline(
        pipeline_name=pipeline_name,
        destination=dlt.destinations.mssql(
            credentials=cfg["target"]["credentials"],
            enable_dataset_name_normalization=False,
        ),
        pipelines_dir=str(workspace / ".dlt" / pipeline_name),
    )


@pytest.fixture()
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
