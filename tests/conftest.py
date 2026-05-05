"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner


@pytest.fixture()
def cli_runner() -> CliRunner:
    """Typer's testing runner; invokes `das` commands in-process."""
    return CliRunner()


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A real DAS workspace in a tmp dir, env vars set, cwd switched."""
    target = tmp_path / "test.duckdb"
    landing = tmp_path / "landing"
    monkeypatch.setenv("DAS_TARGET_DB", str(target))
    monkeypatch.setenv("DAS_LANDING_URL", str(landing))
    monkeypatch.chdir(tmp_path)
    yield tmp_path


@pytest.fixture()
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
