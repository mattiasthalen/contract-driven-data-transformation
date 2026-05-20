"""SQL generation for the DuckDB-vectorized P2 load path. See ADR-0028."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dlt.common.normalizers.naming.snake_case import NamingConvention

from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.odcs import LogicalType, OdcsProperty

if TYPE_CHECKING:
    from das_cli.contracts.loader import LoadedContract

# dlt normalizes column names with snake_case on write; the on-disk Delta
# columns are therefore in snake_case while the in-flight projected columns
# carry the original contract case. We bridge the two when reading prior
# state via delta_scan. See ADR-0028.
_NAMING = NamingConvention()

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


_EXTRACTED_AT_EXPR = "to_timestamp(CAST(_dlt_load_id AS DOUBLE))"


def extracted_at_sql() -> str:
    """`_extracted_at` projection. `_dlt_load_id` is a top-level column on each
    landing JSONL line (it is sibling to `_data`, not nested inside it).
    """
    return f"{_EXTRACTED_AT_EXPR} AS _extracted_at"


def extracted_on_sql() -> str:
    """`_extracted_on` projection (DATE of `_extracted_at`)."""
    return f"CAST({_EXTRACTED_AT_EXPR} AS DATE) AS _extracted_on"


@dataclass(frozen=True)
class BuiltQuery:
    """Outputs from build_query — both SQL variants and the Delta-table bind.

    The landing JSONL files are resolved separately via
    `landing_fs.list_landing_files` and bound as the first `read_json`
    parameter — DuckDB's abfss reader cannot expand the recursive glob, so
    the file list is resolved with fsspec instead. See ADR-0028.
    """

    sql_incremental: str
    sql_first_load: str
    delta_url: str


def build_query(
    *,
    contract: LoadedContract,
    hash_exclude: set[str],
    bucket_url: str,
    dataset: str,
    primary_key: list[str],
) -> BuiltQuery:
    """Build the two SQL variants and resolve the Delta-table URL.

    Returns parameter binds via the BuiltQuery dataclass — callers pass these as
    DuckDB parameters, never string-interpolated into SQL. See ADR-0028.
    """
    schema = contract.contract.primary_schema
    properties = schema.properties
    table_name = schema.physicalName or contract.resource_name

    projections = [project_column_sql(p) for p in properties]
    projections.append(extracted_at_sql())
    projections.append(extracted_on_sql())
    projections.append(row_hash_sql(properties, hash_exclude=hash_exclude))

    pk_cols_quoted = ", ".join(f'"{c}"' for c in primary_key)
    # delta_scan returns dlt-normalized (snake_case) column names; alias them
    # back to the contract-case names so the LEFT JOIN USING(...) clause finds
    # matching identifiers in both projected_latest and prior.
    pk_prior_select = ", ".join(
        f'"{_NAMING.normalize_identifier(c)}" AS "{c}"' for c in primary_key
    )
    pk_prior_partition = ", ".join(f'"{_NAMING.normalize_identifier(c)}"' for c in primary_key)
    select_block = ",\n    ".join(projections)

    projected_cte = (
        "WITH projected AS (\n"
        f"    SELECT\n    {select_block}\n"
        "    FROM read_json(\n"
        "        ?,\n"
        "        format='newline_delimited',\n"
        "        compression='gzip',\n"
        "        columns={'_data': 'JSON', '_dlt_load_id': 'VARCHAR', '_dlt_id': 'VARCHAR'}\n"
        "    )\n"
        "),\n"
        "projected_latest AS (\n"
        "    SELECT * EXCLUDE (rn) FROM (\n"
        "        SELECT *,\n"
        "               ROW_NUMBER() OVER (\n"
        f"                   PARTITION BY {pk_cols_quoted}\n"
        "                   ORDER BY _extracted_at DESC\n"
        "               ) AS rn\n"
        "        FROM projected\n"
        "    )\n"
        "    WHERE rn = 1\n"
        ")"
    )

    sql_first_load = f"{projected_cte}\nSELECT * FROM projected_latest"

    # Pick the latest prior row per PK by `_extracted_at`, breaking ties on
    # `_dlt_load_id DESC` to match the Python path's `load_latest_hash` ordering.
    # The tie-break matters during the one-time Python-then-DuckDB replay: both
    # rows share `_extracted_at` (from landing) but the DuckDB row has the later
    # `_dlt_load_id`, so picking it makes the subsequent load a true no-op.
    # See ADR-0028 §4.2.
    prior_cte = (
        "prior AS (\n"
        f"    SELECT {pk_prior_select}, _row_hash AS prior_hash\n"
        "    FROM delta_scan(?)\n"
        "    QUALIFY ROW_NUMBER() OVER (\n"
        f"        PARTITION BY {pk_prior_partition}\n"
        "        ORDER BY _extracted_at DESC, CAST(_dlt_load_id AS DOUBLE) DESC\n"
        "    ) = 1\n"
        ")"
    )

    sql_incremental = (
        f"{projected_cte},\n{prior_cte}\n"
        "SELECT p.* FROM projected_latest p\n"
        f"LEFT JOIN prior USING ({pk_cols_quoted})\n"
        "WHERE p._row_hash IS DISTINCT FROM prior.prior_hash"
    )

    delta_url = f"{bucket_url.rstrip('/')}/{dataset}/{table_name}"

    return BuiltQuery(
        sql_incremental=sql_incremental,
        sql_first_load=sql_first_load,
        delta_url=delta_url,
    )
