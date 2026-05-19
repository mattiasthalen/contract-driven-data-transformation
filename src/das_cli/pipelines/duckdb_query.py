"""SQL generation for the DuckDB-vectorized P2 load path. See ADR-0028."""

from __future__ import annotations

import re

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

# See ADR-0027: decimal precision/scale honored from physicalType.
_DECIMAL_RE = re.compile(r"decimal\((\d+),\s*(\d+)\)", re.IGNORECASE)


def _sql_type_for(prop: OdcsProperty) -> str:
    if prop.logicalType == "number" and prop.physicalType:
        m = _DECIMAL_RE.match(prop.physicalType)
        if m:
            return f"DECIMAL({int(m.group(1))},{int(m.group(2))})"
    return _LOGICAL_TO_SQL_TYPE[prop.logicalType]


def project_column_sql(prop: OdcsProperty) -> str:
    """Return the `CAST(_data->… AS T) AS "<name>"` projection for one column."""
    sql_type = _sql_type_for(prop)
    is_json = prop.logicalType in {"object", "array"}
    source_path = get_das_value(prop.custom_properties, "das.source_path")
    segments = source_path.split(".") if source_path else [prop.physicalName or prop.name]

    expr = "_data"
    for seg in segments[:-1]:
        expr += f"->'{seg}'"
    final_arrow = "->" if is_json else "->>"
    expr += f"{final_arrow}'{segments[-1]}'"
    return f'CAST({expr} AS {sql_type}) AS "{prop.name}"'


def row_hash_sql(
    properties: list[OdcsProperty],
    *,
    hash_exclude: set[str],
) -> str:
    """Build the SQL fragment that computes _row_hash for one projected row.

    Uses ASCII control bytes via chr(): chr(31) (Unit Separator) joins columns,
    chr(30) (Record Separator) represents NULL. These characters cannot appear in
    text values from JSON sources, so collisions between distinct rows are
    impossible by construction. See ADR-0028 §C.
    """
    fragments = [
        f'coalesce(CAST("{p.name}" AS VARCHAR), chr(30))'
        for p in properties
        if p.name not in hash_exclude
    ]
    return f"md5(concat_ws(chr(31), {', '.join(fragments)})) AS _row_hash"


_EXTRACTED_AT_EXPR = "to_timestamp(CAST(_dlt_load_id AS DOUBLE)) AT TIME ZONE 'UTC'"


def extracted_at_sql() -> str:
    """`_extracted_at` projection. `_dlt_load_id` is a top-level column on each
    landing JSONL line (it is sibling to `_data`, not nested inside it).
    """
    return f"{_EXTRACTED_AT_EXPR} AS _extracted_at"


def extracted_on_sql() -> str:
    """`_extracted_on` projection (DATE of `_extracted_at`)."""
    return f"CAST({_EXTRACTED_AT_EXPR} AS DATE) AS _extracted_on"
