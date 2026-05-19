"""Unit tests for the DuckDB SQL builder (ADR-0028)."""

from __future__ import annotations

from typing import Any

from das_cli.contracts.odcs import OdcsProperty
from das_cli.pipelines.duckdb_query import project_column_sql


def _prop(**kwargs: Any) -> OdcsProperty:
    defaults: dict[str, Any] = dict(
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


def test_project_string_from_physical_name() -> None:
    p = _prop(name="ProductName", physicalName="ProductName", logicalType="string")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'ProductName' AS VARCHAR) AS \"ProductName\""


def test_project_integer() -> None:
    p = _prop(name="ProductId", physicalName="ProductId", logicalType="integer")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'ProductId' AS BIGINT) AS \"ProductId\""


def test_project_number_default_is_double() -> None:
    p = _prop(name="Price", physicalName="Price", logicalType="number")
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Price' AS DOUBLE) AS \"Price\""
