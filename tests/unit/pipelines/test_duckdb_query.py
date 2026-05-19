"""Unit tests for the DuckDB SQL builder (ADR-0028)."""

from __future__ import annotations

from typing import Any

from das_cli.contracts.odcs import CustomProperty, OdcsProperty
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
    # OdcsProperty uses the ODCS alias `customProperties`; remap so the field
    # actually populates (with extra="allow" the snake_case kwarg is silently
    # treated as an extra otherwise).
    defaults["customProperties"] = defaults.pop("custom_properties")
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


def _source_path(path: str) -> list[CustomProperty]:
    return [CustomProperty(property="das.source_path", value=path)]


def test_project_nested_path_two_levels() -> None:
    p = _prop(
        name="CustomerName",
        physicalName="CustomerName",
        logicalType="string",
        custom_properties=_source_path("Customer.Name"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Customer'->>'Name' AS VARCHAR) AS \"CustomerName\""


def test_project_nested_path_three_levels() -> None:
    p = _prop(
        name="City",
        logicalType="string",
        custom_properties=_source_path("Customer.Address.City"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Customer'->'Address'->>'City' AS VARCHAR) AS \"City\""


def test_project_nested_path_to_json_keeps_arrow_subtree() -> None:
    p = _prop(
        name="Tags",
        logicalType="array",
        custom_properties=_source_path("Meta.Tags"),
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->'Meta'->'Tags' AS JSON) AS \"Tags\""


def test_project_decimal_with_precision_and_scale() -> None:
    p = _prop(
        name="UnitPrice",
        physicalName="UnitPrice",
        logicalType="number",
        physicalType="decimal(18,4)",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'UnitPrice' AS DECIMAL(18,4)) AS \"UnitPrice\""


def test_project_decimal_adr_0027_fallback() -> None:
    p = _prop(
        name="Amount",
        physicalName="Amount",
        logicalType="number",
        physicalType="decimal(38,9)",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Amount' AS DECIMAL(38,9)) AS \"Amount\""


def test_project_number_with_double_physicaltype_stays_double() -> None:
    p = _prop(
        name="Ratio",
        physicalName="Ratio",
        logicalType="number",
        physicalType="double",
    )
    sql = project_column_sql(p)
    assert sql == "CAST(_data->>'Ratio' AS DOUBLE) AS \"Ratio\""
