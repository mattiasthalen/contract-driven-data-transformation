"""SQL generation for the DuckDB-vectorized P2 load path. See ADR-0028."""

from __future__ import annotations

from das_cli.contracts.custom_properties import get_das_value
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
    """Return the `CAST(_data->… AS T) AS "<name>"` projection for one column."""
    sql_type = _LOGICAL_TO_SQL_TYPE[prop.logicalType]
    is_json = prop.logicalType in {"object", "array"}
    source_path = get_das_value(prop.custom_properties, "das.source_path")
    segments = source_path.split(".") if source_path else [prop.physicalName or prop.name]

    expr = "_data"
    for seg in segments[:-1]:
        expr += f"->'{seg}'"
    final_arrow = "->" if is_json else "->>"
    expr += f"{final_arrow}'{segments[-1]}'"
    return f'CAST({expr} AS {sql_type}) AS "{prop.name}"'
