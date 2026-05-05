"""Bootstrap ODCS contracts from an OpenAPI document.

For v0.1 we walk OpenAPI's components.schemas directly. The plan calls for
delegation to datacontract-cli (ADR-0006); we keep the in-process walker as
the implementation, with a clear extension point for delegation when
datacontract-cli's import surface stabilizes for our needs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from das_cli.bootstrap.naming import snake_case
from das_cli.contracts.loader import LoadedContract
from das_cli.contracts.odcs import (
    CustomProperty,
    OdcsContract,
    OdcsInfo,
    OdcsProperty,
    OdcsSchema,
)

_FORMAT_TO_LOGICAL: dict[tuple[str, str], tuple[str, str | None]] = {
    ("string", "date-time"): ("timestamp", None),
    ("string", "date"): ("date", None),
    ("string", "uuid"): ("string", None),
    ("string", "byte"): ("string", None),
    ("integer", "int32"): ("integer", None),
    ("integer", "int64"): ("integer", "bigint"),
    ("number", "double"): ("number", None),
    ("number", "float"): ("number", None),
    ("number", "decimal"): ("number", "decimal(19,4)"),
}

_TYPE_TO_LOGICAL: dict[str, tuple[str, str | None]] = {
    "string": ("string", None),
    "integer": ("integer", None),
    "number": ("number", None),
    "boolean": ("boolean", None),
    "object": ("object", None),
    "array": ("array", None),
}

_CURSOR_HINTS = ("modified_at", "modified_date", "last_modified", "updated_at", "updated_date")


def _pluralize(name: str) -> str:
    snake = snake_case(name)
    if snake.endswith("s"):
        return snake
    if snake.endswith("y") and not snake.endswith(("ay", "ey", "iy", "oy", "uy")):
        return snake[:-1] + "ies"
    return snake + "s"


def _logical_for(prop: dict[str, Any]) -> tuple[str, str | None]:
    t = prop.get("type", "string")
    fmt = prop.get("format")
    if fmt and (t, fmt) in _FORMAT_TO_LOGICAL:
        return _FORMAT_TO_LOGICAL[(t, fmt)]
    return _TYPE_TO_LOGICAL.get(t, ("string", None))


def _is_pk_candidate(snake_name: str, schema_name: str) -> bool:
    schema_snake = snake_case(schema_name)
    return snake_name in {"id", f"{schema_snake}_id"}


def _build_property(
    prop_name: str,
    prop_schema: dict[str, Any],
    *,
    required_set: set[str],
    schema_name: str,
) -> OdcsProperty:
    snake = snake_case(prop_name)
    logical, physical = _logical_for(prop_schema)
    return OdcsProperty(
        name=snake,
        physicalName=prop_name,
        logicalType=logical,  # type: ignore[arg-type]
        physicalType=physical,
        required=prop_name in required_set,
        primaryKey=_is_pk_candidate(snake, schema_name),
    )


def _pick_cursor(properties: list[OdcsProperty]) -> str | None:
    names = {p.name for p in properties}
    for hint in _CURSOR_HINTS:
        if hint in names:
            return hint
    return None


def _build_contract(
    schema_name: str, schema: dict[str, Any], *, source_name: str
) -> LoadedContract:
    required_set = set(schema.get("required", []))
    properties_obj = schema.get("properties", {})
    properties = [
        _build_property(name, sub, required_set=required_set, schema_name=schema_name)
        for name, sub in properties_obj.items()
    ]

    resource_name = _pluralize(schema_name)
    cursor = _pick_cursor(properties)
    cps: list[CustomProperty] = [
        CustomProperty(
            property="das.spec_ref",
            value={"kind": "openapi", "path": f"#/components/schemas/{schema_name}"},
        ),
    ]
    if cursor:
        cps.append(CustomProperty(property="das.cursor", value=cursor))

    contract = OdcsContract(
        apiVersion="v3.0.0",
        kind="DataContract",
        id=f"{source_name}.{resource_name}",
        name=schema_name,
        version="0.1.0",
        status="draft",
        info=OdcsInfo(title=schema_name, owner="data-platform"),
        schema=[
            OdcsSchema(
                name=resource_name,
                physicalName=resource_name,
                physicalType="table",
                properties=properties,
            )
        ],
        customProperties=cps,
    )

    return LoadedContract(
        path=Path(f"{resource_name}.odcs.yaml"),
        resource_name=resource_name,
        contract=contract,
    )


def bootstrap_openapi_contracts(
    document: dict[str, Any],
    *,
    source_name: str,
) -> list[LoadedContract]:
    """Walk components.schemas and emit one LoadedContract per object schema."""
    schemas = document.get("components", {}).get("schemas", {})
    out: list[LoadedContract] = []
    for name, schema in schemas.items():
        if schema.get("type") != "object":
            continue
        out.append(_build_contract(name, schema, source_name=source_name))
    return out
