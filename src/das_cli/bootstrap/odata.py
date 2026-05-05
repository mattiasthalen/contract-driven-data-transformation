"""Parse OData $metadata XML and emit ODCS LoadedContracts.

See ADR-0006: bootstrap mix.
We use stdlib ElementTree rather than pyodata for v0.1 — pyodata's loader
requires a live HTTP service. The $metadata XML structure is well-defined
enough to walk directly.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

from das_cli.bootstrap.naming import snake_case
from das_cli.contracts.loader import LoadedContract
from das_cli.contracts.odcs import (
    CustomProperty,
    OdcsContract,
    OdcsInfo,
    OdcsProperty,
    OdcsSchema,
)

_NS = {
    "edmx": "http://docs.oasis-open.org/odata/ns/edmx",
    "edm": "http://docs.oasis-open.org/odata/ns/edm",
}

_EDM_TO_LOGICAL: dict[str, tuple[str, str | None]] = {
    "Edm.String": ("string", None),
    "Edm.Boolean": ("boolean", None),
    "Edm.Int16": ("integer", None),
    "Edm.Int32": ("integer", None),
    "Edm.Int64": ("integer", "bigint"),
    "Edm.Single": ("number", None),
    "Edm.Double": ("number", None),
    "Edm.DateTimeOffset": ("timestamp", None),
    "Edm.DateTime": ("timestamp", None),
    "Edm.Date": ("date", None),
    "Edm.Guid": ("string", None),
    "Edm.Binary": ("string", None),
}

_CURSOR_HINTS = ("ModifiedDate", "LastModified", "UpdatedAt", "UpdatedDate")


def _pluralize(name: str) -> str:
    """Very simple pluralizer for resource names (Product → products)."""
    snake = snake_case(name)
    if snake.endswith("s"):
        return snake
    if snake.endswith("y") and not snake.endswith(("ay", "ey", "iy", "oy", "uy")):
        return snake[:-1] + "ies"
    return snake + "s"


def _logical_for(
    edm_type: str, *, precision: str | None, scale: str | None
) -> tuple[str, str | None]:
    if edm_type == "Edm.Decimal":
        if precision and scale is not None:
            return ("number", f"decimal({precision},{scale})")
        return ("number", "decimal(19,4)")  # safe default
    if edm_type in _EDM_TO_LOGICAL:
        return _EDM_TO_LOGICAL[edm_type]
    return ("string", None)


def _build_property(elem: ElementTree.Element, *, key_names: set[str]) -> OdcsProperty:
    edm_name = elem.get("Name", "")
    edm_type = elem.get("Type", "Edm.String")
    nullable = elem.get("Nullable", "true").lower() != "false"
    precision = elem.get("Precision")
    scale = elem.get("Scale")

    logical, physical = _logical_for(edm_type, precision=precision, scale=scale)

    return OdcsProperty(
        name=snake_case(edm_name),
        physicalName=edm_name,
        logicalType=logical,  # type: ignore[arg-type]
        physicalType=physical,
        required=not nullable,
        primaryKey=edm_name in key_names,
    )


def _pick_cursor(properties: list[OdcsProperty]) -> str | None:
    by_physical = {p.physicalName: p for p in properties}
    for hint in _CURSOR_HINTS:
        if hint in by_physical:
            return by_physical[hint].name
    return None


def _build_contract(entity: ElementTree.Element, source_name: str) -> LoadedContract:
    type_name = entity.get("Name", "")
    key_names: set[str] = set()
    key_elem = entity.find("edm:Key", _NS)
    if key_elem is not None:
        for ref in key_elem.findall("edm:PropertyRef", _NS):
            n = ref.get("Name")
            if n:
                key_names.add(n)

    properties = [
        _build_property(p, key_names=key_names) for p in entity.findall("edm:Property", _NS)
    ]

    resource_name = _pluralize(type_name)
    contract = OdcsContract(
        apiVersion="v3.0.0",
        kind="DataContract",
        id=f"{source_name}.{resource_name}",
        name=type_name,
        version="0.1.0",
        status="draft",
        info=OdcsInfo(title=type_name, owner="data-platform"),
        schema=[
            OdcsSchema(
                name=resource_name,
                physicalName=resource_name,
                physicalType="table",
                properties=properties,
            )
        ],
        customProperties=_build_custom_properties(type_name, properties),
    )

    return LoadedContract(
        path=Path(f"{resource_name}.odcs.yaml"),
        resource_name=resource_name,
        contract=contract,
    )


def _build_custom_properties(
    type_name: str, properties: list[OdcsProperty]
) -> list[CustomProperty]:
    cps: list[CustomProperty] = [
        CustomProperty(property="das.spec_ref", value={"kind": "odata", "type": type_name}),
    ]
    cursor = _pick_cursor(properties)
    if cursor:
        cps.append(CustomProperty(property="das.cursor", value=cursor))
    return cps


def bootstrap_odata_contracts(metadata_xml: str, *, source_name: str) -> list[LoadedContract]:
    """Parse $metadata XML and return one LoadedContract per EntityType."""
    root = ElementTree.fromstring(metadata_xml)
    out: list[LoadedContract] = []
    for entity in root.iter(f"{{{_NS['edm']}}}EntityType"):
        out.append(_build_contract(entity, source_name=source_name))
    return out
