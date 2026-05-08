"""Unit tests pinning the SQL emitted by `load_latest_hash`. See ADR-0019."""

from __future__ import annotations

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
