from pathlib import Path

import pytest

from das_cli.bootstrap.odata import bootstrap_odata_contracts


@pytest.fixture
def sample_xml(fixtures_dir: Path) -> str:
    return (fixtures_dir / "sample_odata_metadata.xml").read_text()


def test_emits_one_contract_per_entity_type(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    names = sorted(c.contract.id for c in contracts)
    assert names == ["adventureworks.departments", "adventureworks.products"]


def test_property_names_snake_cased(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    names = [p.name for p in products.contract.primary_schema.properties]
    assert names == ["product_id", "name", "list_price", "modified_date"]


def test_physical_names_preserved(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    physical = [p.physicalName for p in products.contract.primary_schema.properties]
    assert physical == ["ProductId", "Name", "ListPrice", "ModifiedDate"]


def test_decimal_with_precision_scale(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    list_price = next(
        p for p in products.contract.primary_schema.properties if p.name == "list_price"
    )
    assert list_price.logicalType == "number"
    assert list_price.physicalType == "decimal(19,4)"


def test_int32_maps_to_integer(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    pid = next(p for p in products.contract.primary_schema.properties if p.name == "product_id")
    assert pid.logicalType == "integer"
    assert pid.primaryKey is True
    assert pid.required is True


def test_datetime_offset_to_timestamp(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    md = next(p for p in products.contract.primary_schema.properties if p.name == "modified_date")
    assert md.logicalType == "timestamp"


def test_cursor_heuristic_picks_modified_date(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    cursor_prop = next(p for p in products.contract.custom_properties if p.property == "das.cursor")
    assert cursor_prop.value == "modified_date"


def test_spec_ref_added(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    products = next(c for c in contracts if c.resource_name == "products")
    spec = next(p for p in products.contract.custom_properties if p.property == "das.spec_ref")
    assert spec.value == {"kind": "odata", "type": "Product", "entity_set": "Products"}


def test_no_cursor_when_no_modified_date(sample_xml: str) -> None:
    contracts = bootstrap_odata_contracts(sample_xml, source_name="adventureworks")
    dept = next(c for c in contracts if c.resource_name == "departments")
    cursor_props = [p for p in dept.contract.custom_properties if p.property == "das.cursor"]
    assert cursor_props == []
