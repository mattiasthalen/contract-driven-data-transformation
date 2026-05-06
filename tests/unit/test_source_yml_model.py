from typing import Any

import pytest
from pydantic import ValidationError

from das_cli.models.source_yml import SourceConfig

VALID: dict[str, Any] = {
    "type": "odata",
    "endpoint": "https://example.com/odata/v1",
    "spec": {
        "kind": "odata",
        "metadata_url": "https://example.com/odata/v1/$metadata",
    },
    "auth": {"type": "bearer", "token": "secret"},
    "ownership": {"team": "data-platform"},
}


def test_valid_source_parses() -> None:
    cfg = SourceConfig.model_validate(VALID)
    assert cfg.type == "odata"
    assert cfg.spec.kind == "odata"
    assert cfg.auth.type == "bearer"
    assert cfg.ownership.team == "data-platform"


def test_auth_type_validated() -> None:
    payload = {**VALID, "auth": {"type": "weird", "token": "x"}}
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(payload)


def test_no_auth_allowed() -> None:
    payload = {**VALID, "auth": {"type": "none"}}
    cfg = SourceConfig.model_validate(payload)
    assert cfg.auth.type == "none"


def test_spec_kind_validated() -> None:
    payload = {**VALID, "spec": {"kind": "weird"}}
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(payload)


def test_type_required() -> None:
    payload = {k: v for k, v in VALID.items() if k != "type"}
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(payload)
