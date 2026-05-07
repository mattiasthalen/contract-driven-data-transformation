"""Unit tests for _build_destination dispatch. See ADR-0016."""

from __future__ import annotations

import pytest

from das_cli.models.das_yaml import TargetConfig
from das_cli.pipelines.load import _build_destination


def test_duckdb_dispatch_returns_duckdb_destination() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./test.duckdb"})
    dest = _build_destination(target)
    # dlt destinations expose a destination_type attribute; assert on that.
    # The dlt duckdb factory reports destination_type as "dlt.destinations.duckdb".
    assert dest.destination_type == "dlt.destinations.duckdb"


def test_duckdb_dispatch_forwards_database_path() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./custom.duckdb"})
    dest = _build_destination(target)
    # config_params is the public surface for dlt destination factories.
    assert dest.config_params["credentials"] == "./custom.duckdb"


def test_duckdb_dispatch_defaults_database_when_missing() -> None:
    target = TargetConfig(destination="duckdb", credentials={})
    dest = _build_destination(target)
    assert dest.config_params["credentials"] == "./das.duckdb"


def test_duckdb_dispatch_disables_dataset_name_normalization() -> None:
    target = TargetConfig(destination="duckdb", credentials={"database": "./x.duckdb"})
    dest = _build_destination(target)
    assert dest.config_params["enable_dataset_name_normalization"] is False


def test_unknown_destination_raises_value_error() -> None:
    target = TargetConfig(destination="postgres", credentials={})
    with pytest.raises(ValueError, match=r"Unsupported target\.destination"):
        _build_destination(target)
