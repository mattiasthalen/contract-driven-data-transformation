import json
from pathlib import Path
from typing import Any

import pytest

from das_cli.bootstrap.openapi import bootstrap_openapi_contracts


@pytest.fixture
def sample_doc(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "sample_openapi.json").read_text())  # type: ignore[no-any-return]


def _by_name(contracts: list, resource_name: str):  # noqa: ANN001, ANN202
    return next(c for c in contracts if c.resource_name == resource_name)


def test_emits_one_contract_per_schema(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    names = sorted(c.resource_name for c in contracts)
    assert names == ["customers", "orders", "regions"]


def test_property_names_snake_cased(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    names = [p.name for p in cust.contract.primary_schema.properties]
    assert names == ["customer_id", "company_name", "credit_limit", "modified_at"]


def test_required_fields_marked(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    by_name = {p.name: p for p in cust.contract.primary_schema.properties}
    assert by_name["customer_id"].required is True
    assert by_name["company_name"].required is True
    assert by_name["credit_limit"].required is False


def test_id_field_inferred_as_pk(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    by_name = {p.name: p for p in cust.contract.primary_schema.properties}
    assert by_name["customer_id"].primaryKey is True


def test_date_time_format_to_timestamp(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    by_name = {p.name: p for p in cust.contract.primary_schema.properties}
    assert by_name["modified_at"].logicalType == "timestamp"


def test_spec_ref_points_to_schema(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    spec = next(p for p in cust.contract.custom_properties if p.property == "das.spec_ref")
    assert spec.value == {"kind": "openapi", "path": "#/components/schemas/Customer"}


def test_cursor_heuristic(sample_doc: dict[str, Any]) -> None:
    contracts = bootstrap_openapi_contracts(sample_doc, source_name="northwind")
    cust = _by_name(contracts, "customers")
    cursor = next((p for p in cust.contract.custom_properties if p.property == "das.cursor"), None)
    assert cursor is not None
    assert cursor.value == "modified_at"
