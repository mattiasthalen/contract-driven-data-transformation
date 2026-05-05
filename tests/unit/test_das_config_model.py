from typing import Any

import pytest
from pydantic import ValidationError

from das_cli.models.das_yaml import DasConfig

VALID: dict[str, Any] = {
    "target": {
        "destination": "duckdb",
        "credentials": {"database": "./das.duckdb"},
    },
    "landing": {
        "bucket_url": "./landing",
        "credentials": {},
    },
    "contracts": {"root": "./contracts"},
    "dataset": {"prefix": "das"},
    "defaults": {
        "write_disposition": "append",
        "change_detection": "row_hash",
        "schema_contract": {
            "tables": "freeze",
            "columns": "freeze",
            "data_type": "freeze",
        },
    },
}


def test_valid_config_parses() -> None:
    cfg = DasConfig.model_validate(VALID)
    assert cfg.target.destination == "duckdb"
    assert cfg.target.credentials["database"] == "./das.duckdb"
    assert cfg.landing.bucket_url == "./landing"
    assert cfg.dataset.prefix == "das"
    assert cfg.defaults.write_disposition == "append"


def test_dataset_prefix_optional() -> None:
    payload = {**VALID, "dataset": {}}
    cfg = DasConfig.model_validate(payload)
    assert cfg.dataset.prefix is None


def test_change_detection_must_be_known() -> None:
    payload = {**VALID, "defaults": {**VALID["defaults"], "change_detection": "weird"}}
    with pytest.raises(ValidationError):
        DasConfig.model_validate(payload)


def test_schema_contract_modes_validated() -> None:
    payload = {
        **VALID,
        "defaults": {
            **VALID["defaults"],
            "schema_contract": {"tables": "wrong", "columns": "freeze", "data_type": "freeze"},
        },
    }
    with pytest.raises(ValidationError):
        DasConfig.model_validate(payload)


def test_target_destination_required() -> None:
    payload = {**VALID, "target": {"credentials": {}}}
    with pytest.raises(ValidationError):
        DasConfig.model_validate(payload)
