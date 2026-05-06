from pathlib import Path

from das_cli.contracts.validator import (
    ValidationIssue,
    validate_workspace,
)

DAS_YAML = """\
target:
  destination: duckdb
  credentials: { database: ./das.duckdb }
landing:
  bucket_url: ./landing
  credentials: {}
contracts: { root: ./contracts }
dataset: {}
defaults:
  write_disposition: append
  change_detection: row_hash
  schema_contract: { tables: freeze, columns: freeze, data_type: freeze }
"""

SOURCE_YML = """\
type: odata
endpoint: https://example.com/odata/v1
spec:
  kind: odata
  metadata_url: https://example.com/odata/v1/$metadata
auth: { type: none }
"""

PRODUCTS = """\
apiVersion: v3.0.0
kind: DataContract
id: adventureworks.products
name: Products
version: 0.1.0
status: draft
info: { title: Products, owner: data-platform }
schema:
  - name: products
    physicalName: products
    physicalType: table
    properties:
      - { name: product_id, physicalName: ProductId, logicalType: integer,
          physicalType: bigint, required: true, primaryKey: true }
      - { name: name, physicalName: Name, logicalType: string, required: true }
      - { name: modified_at, physicalName: ModifiedDate, logicalType: timestamp }
customProperties:
  - { property: das.cursor, value: modified_at }
"""


def _make_workspace(
    tmp: Path, das_yaml: str = DAS_YAML, source_yml: str = SOURCE_YML, products: str = PRODUCTS
) -> None:
    (tmp / "das.yaml").write_text(das_yaml)
    src = tmp / "contracts" / "adventureworks"
    src.mkdir(parents=True)
    (src / "_source.yml").write_text(source_yml)
    (src / "products.odcs.yaml").write_text(products)


def test_clean_workspace_validates(tmp_path: Path) -> None:
    _make_workspace(tmp_path)
    issues = validate_workspace(tmp_path / "das.yaml")
    assert issues == []


def test_missing_das_yaml(tmp_path: Path) -> None:
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("das.yaml" in i.message for i in issues)


def test_unknown_das_key_fails(tmp_path: Path) -> None:
    bad = PRODUCTS.replace(
        "{ property: das.cursor, value: modified_at }",
        "{ property: das.unknown, value: x }",
    )
    _make_workspace(tmp_path, products=bad)
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("das.unknown" in i.message for i in issues)


def test_cursor_must_name_existing_column(tmp_path: Path) -> None:
    bad = PRODUCTS.replace("value: modified_at", "value: nonexistent")
    _make_workspace(tmp_path, products=bad)
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("cursor" in i.message and "nonexistent" in i.message for i in issues)


def test_row_hash_change_detection_requires_pk(tmp_path: Path) -> None:
    no_pk = PRODUCTS.replace(", primaryKey: true", "")
    _make_workspace(tmp_path, products=no_pk)
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("primary key" in i.message.lower() for i in issues)


def test_duplicate_property_names_fail(tmp_path: Path) -> None:
    dup = PRODUCTS.replace(
        "{ name: name, physicalName: Name, logicalType: string, required: true }",
        "{ name: product_id, physicalName: Name, logicalType: string, required: true }",
    )
    _make_workspace(tmp_path, products=dup)
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("duplicate" in i.message.lower() for i in issues)


def test_missing_source_yml_in_dir(tmp_path: Path) -> None:
    _make_workspace(tmp_path)
    (tmp_path / "contracts" / "adventureworks" / "_source.yml").unlink()
    issues = validate_workspace(tmp_path / "das.yaml")
    assert any("_source.yml" in i.message for i in issues)


def test_validation_issue_has_path() -> None:
    issue = ValidationIssue(path="x.yaml", message="bad")
    assert issue.path == "x.yaml"
