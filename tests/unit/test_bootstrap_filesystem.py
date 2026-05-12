"""Unit tests for filesystem bootstrap. See ADR-0022."""

from __future__ import annotations

from pathlib import Path

import pytest

from das_cli.bootstrap.filesystem import bootstrap_filesystem_contracts
from das_cli.contracts.custom_properties import get_das_value
from das_cli.models.source_yml import SourceConfig


def _scfg(endpoint: str) -> SourceConfig:
    return SourceConfig.model_validate(
        {
            "type": "filesystem",
            "endpoint": endpoint,
            "spec": {"kind": "filesystem"},
            "auth": {"type": "none"},
        }
    )


def test_emits_one_contract_per_csv(tmp_path: Path) -> None:
    (tmp_path / "customers.csv").write_text("id,name\n1,Alice\n")
    (tmp_path / "orders.csv").write_text("order_id,amount\n10,99.50\n")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    names = sorted(c.resource_name for c in contracts)
    assert names == ["customers", "orders"]


def test_columns_taken_from_header_row(tmp_path: Path) -> None:
    (tmp_path / "customers.csv").write_text("id,name,email\n1,Alice,a@x\n")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    schema = contracts[0].contract.primary_schema
    assert [p.name for p in schema.properties] == ["id", "name", "email"]


def test_types_default_to_string(tmp_path: Path) -> None:
    (tmp_path / "x.csv").write_text("a,b\n1,2\n")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    types = [p.logicalType for p in contracts[0].contract.primary_schema.properties]
    assert types == ["string", "string"]


def test_spec_ref_records_filename(tmp_path: Path) -> None:
    (tmp_path / "customers.csv").write_text("id\n1\n")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    spec_ref = get_das_value(
        contracts[0].contract.custom_properties, "das.spec_ref"
    )
    assert spec_ref == {
        "kind": "filesystem",
        "format": "csv",
        "path": "customers.csv",
    }


def test_resource_name_snake_cased(tmp_path: Path) -> None:
    (tmp_path / "CustomerOrders.csv").write_text("Id\n1\n")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    assert contracts[0].resource_name == "customer_orders"


def test_skips_non_csv_files(tmp_path: Path) -> None:
    (tmp_path / "customers.csv").write_text("id\n1\n")
    (tmp_path / "readme.txt").write_text("hello")
    (tmp_path / "notes.md").write_text("# notes")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    names = [c.resource_name for c in contracts]
    assert names == ["customers"]


def test_empty_directory_returns_empty_list(tmp_path: Path) -> None:
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    assert contracts == []


def test_empty_csv_emits_contract_with_no_properties(tmp_path: Path) -> None:
    """A CSV with no header row produces an empty-schema contract.

    Bootstrap leaves the contract in a state the user can edit; the validator
    will then flag the empty schema if they try to ingest.
    """
    (tmp_path / "x.csv").write_text("")
    contracts = bootstrap_filesystem_contracts(
        _scfg(str(tmp_path)), source_name="files"
    )
    assert len(contracts) == 1
    assert contracts[0].contract.primary_schema.properties == []
