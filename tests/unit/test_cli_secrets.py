"""Unit tests for the small helpers added in v0.1.2 (secrets UX)."""

from __future__ import annotations

import pytest

from das_cli.cli import _source_env_prefix


@pytest.mark.parametrize(
    "name,expected",
    [
        ("northwind", "NORTHWIND"),
        ("Northwind", "NORTHWIND"),
        ("my-source", "MY_SOURCE"),
        ("acme.api", "ACME_API"),
        ("a__b", "A_B"),
        ("__leading", "LEADING"),
        ("trailing__", "TRAILING"),
        ("a1b2", "A1B2"),
        ("mixed-case_NAME", "MIXED_CASE_NAME"),
    ],
)
def test_source_env_prefix_normalizes(name: str, expected: str) -> None:
    assert _source_env_prefix(name) == expected


def test_source_env_prefix_rejects_no_alnum() -> None:
    assert _source_env_prefix("___") == ""
    assert _source_env_prefix("---") == ""
    assert _source_env_prefix("") == ""
