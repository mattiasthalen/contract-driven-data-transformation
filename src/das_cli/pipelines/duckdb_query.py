"""SQL generation for the DuckDB-vectorized P2 load path. See ADR-0028."""

from __future__ import annotations

from das_cli.contracts.odcs import LogicalType, OdcsProperty

_LOGICAL_TO_SQL_TYPE: dict[LogicalType, str] = {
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
