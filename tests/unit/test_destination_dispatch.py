"""Unit tests for _build_destination dispatch. See ADR-0016."""

from __future__ import annotations

import pytest

from das_cli.models.das_yaml import TargetConfig
from das_cli.pipelines.load import _build_destination


def test_duckdb_dispatch_returns_duckdb_destination() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./test.duckdb"})
    dest = _build_destination(target)
    # dlt destinations expose a destination_type attribute; assert on that.
    # The dlt duckdb factory reports destination_type as "dlt.destinations.duckdb".
    assert dest.destination_type == "dlt.destinations.duckdb"


def test_duckdb_dispatch_forwards_database_path() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./custom.duckdb"})
    dest = _build_destination(target)
    # config_params is the public surface for dlt destination factories.
    assert dest.config_params["credentials"] == "./custom.duckdb"


def test_duckdb_dispatch_defaults_database_when_missing() -> None:
    target = TargetConfig(destination="duckdb", credentials={})
    dest = _build_destination(target)
    assert dest.config_params["credentials"] == "./das.duckdb"


def test_duckdb_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./x.duckdb"})
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_unknown_destination_raises_value_error() -> None:
    target = TargetConfig(destination="snowflake", credentials={})
    with pytest.raises(
        ValueError,
        match=r"Unsupported target\.destination",
    ):
        _build_destination(target)


def test_ducklake_dispatch_returns_ducklake_destination() -> None:
    target = TargetConfig(
        destination="ducklake",
        credentials={"catalog": "./das.ducklake", "storage": "./ducklake_data"},
    )
    dest = _build_destination(target)
    # The dlt ducklake factory reports destination_type fully-qualified, like duckdb.
    assert dest.destination_type == "dlt.destinations.ducklake"


def test_ducklake_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(
        destination="ducklake",
        credentials={"catalog": "./das.ducklake", "storage": "./ducklake_data"},
    )
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_ducklake_dispatch_auto_prefixes_bare_catalog_path() -> None:
    target = TargetConfig(
        destination="ducklake",
        credentials={"catalog": "./das.ducklake", "storage": "./ducklake_data"},
    )
    dest = _build_destination(target)
    creds = dest.config_params["credentials"]
    assert creds["catalog"] == "duckdb:///./das.ducklake"
    assert creds["storage"] == "./ducklake_data"


def test_ducklake_dispatch_passes_url_catalog_through() -> None:
    target = TargetConfig(
        destination="ducklake",
        credentials={
            "catalog": "postgresql://user:pw@host:5432/cat",
            "storage": "./ducklake_data",
        },
    )
    dest = _build_destination(target)
    creds = dest.config_params["credentials"]
    assert creds["catalog"] == "postgresql://user:pw@host:5432/cat"


def test_ducklake_dispatch_passes_duckdb_url_catalog_through() -> None:
    target = TargetConfig(
        destination="ducklake",
        credentials={
            "catalog": "duckdb:///./other.ducklake",
            "storage": "./ducklake_data",
        },
    )
    dest = _build_destination(target)
    creds = dest.config_params["credentials"]
    assert creds["catalog"] == "duckdb:///./other.ducklake"


def test_delta_dispatch_returns_filesystem_destination() -> None:
    target = TargetConfig(
        destination="delta",
        credentials={"bucket_url": "./das_delta"},
    )
    dest = _build_destination(target)
    # Delta is implemented as a filesystem destination; table_format is set per-resource.
    assert dest.destination_type == "dlt.destinations.filesystem"


def test_delta_dispatch_forwards_bucket_url_verbatim() -> None:
    target = TargetConfig(
        destination="delta",
        credentials={"bucket_url": "./custom_delta"},
    )
    dest = _build_destination(target)
    assert dest.config_params["bucket_url"] == "./custom_delta"


def test_delta_dispatch_defaults_bucket_url_when_missing() -> None:
    target = TargetConfig(destination="delta", credentials={})
    dest = _build_destination(target)
    assert dest.config_params["bucket_url"] == "./das_delta"


def test_delta_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(
        destination="delta",
        credentials={"bucket_url": "./das_delta"},
    )
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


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
