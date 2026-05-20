"""Unit tests for the DuckDB SQL builder (ADR-0028)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from das_cli.contracts.loader import LoadedContract
from das_cli.contracts.odcs import CustomProperty, OdcsContract, OdcsProperty, OdcsSchema
from das_cli.pipelines.duckdb_query import (
    build_query,
    extracted_at_sql,
    extracted_on_sql,
    project_column_sql,
    row_hash_sql,
)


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


def test_row_hash_includes_all_contract_columns() -> None:
    props = [
        _prop(name="ProductId", logicalType="integer"),
        _prop(name="Name", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude=set())
    expected = (
        "md5(concat_ws(chr(31), "
        'coalesce(CAST("ProductId" AS VARCHAR), chr(30)), '
        'coalesce(CAST("Name" AS VARCHAR), chr(30))'
        ")) AS _row_hash"
    )
    assert sql == expected


def test_row_hash_honours_hash_exclude() -> None:
    props = [
        _prop(name="ProductId", logicalType="integer"),
        _prop(name="UpdatedAt", logicalType="timestamp"),
        _prop(name="Name", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude={"UpdatedAt"})
    assert '"UpdatedAt"' not in sql
    assert '"ProductId"' in sql
    assert '"Name"' in sql


def test_row_hash_preserves_contract_order_not_alphabetical() -> None:
    props = [
        _prop(name="zeta", logicalType="string"),
        _prop(name="alpha", logicalType="string"),
    ]
    sql = row_hash_sql(props, hash_exclude=set())
    assert sql.index('"zeta"') < sql.index('"alpha"')


def test_extracted_at_reads_top_level_dlt_load_id() -> None:
    sql = extracted_at_sql()
    assert sql == "to_timestamp(CAST(_dlt_load_id AS DOUBLE)) AS _extracted_at"


def test_extracted_on_casts_to_date() -> None:
    sql = extracted_on_sql()
    assert sql == ("CAST(to_timestamp(CAST(_dlt_load_id AS DOUBLE)) AS DATE) AS _extracted_on")


def _contract(
    properties: list[OdcsProperty],
    *,
    hash_exclude: list[str] | None = None,
    physical_table: str | None = None,
) -> OdcsContract:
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
            if hash_exclude is not None
            else []
        ),
    )


def _lc(contract: OdcsContract, resource_name: str = "products") -> LoadedContract:
    return LoadedContract(
        path=Path("/tmp/x.yaml"),
        resource_name=resource_name,
        contract=contract,
    )


def test_build_query_returns_jsonl_glob_and_delta_url() -> None:
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string", required=True),
    ]
    contract = _contract(props, physical_table="products")
    loaded = _lc(contract)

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


def test_build_query_first_load_has_no_anti_join_cte() -> None:
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string"),
    ]
    loaded = _lc(_contract(props, physical_table="products"))
    r = build_query(
        contract=loaded,
        landing_root="/tmp/landing",
        source="x",
        resource="products",
        hash_exclude=set(),
        bucket_url="/tmp/delta",
        dataset="das_x",
        primary_key=["ProductId"],
    )
    assert "LEFT JOIN" not in r.sql_first_load
    assert "prior" not in r.sql_first_load


def test_build_query_incremental_dedupes_by_pk() -> None:
    props = [
        _prop(name="ProductId", logicalType="integer", primaryKey=True, required=True),
        _prop(name="Name", logicalType="string"),
    ]
    loaded = _lc(_contract(props, physical_table="products"))
    r = build_query(
        contract=loaded,
        landing_root="/tmp/landing",
        source="x",
        resource="products",
        hash_exclude=set(),
        bucket_url="/tmp/delta",
        dataset="das_x",
        primary_key=["ProductId"],
    )
    assert "ROW_NUMBER() OVER" in r.sql_incremental
    assert 'PARTITION BY "ProductId"' in r.sql_incremental
    assert "IS DISTINCT FROM" in r.sql_incremental


def test_build_query_composite_primary_key() -> None:
    props = [
        _prop(name="A", logicalType="integer", primaryKey=True, required=True),
        _prop(name="B", logicalType="string", primaryKey=True, required=True),
        _prop(name="V", logicalType="string"),
    ]
    loaded = _lc(_contract(props, physical_table="t"), resource_name="t")
    r = build_query(
        contract=loaded,
        landing_root="/tmp/landing",
        source="x",
        resource="t",
        hash_exclude=set(),
        bucket_url="/tmp/delta",
        dataset="das_x",
        primary_key=["A", "B"],
    )
    assert 'PARTITION BY "A", "B"' in r.sql_incremental
    assert 'USING ("A", "B")' in r.sql_incremental
