from pathlib import Path

import pytest
import responses
from typer.testing import CliRunner

from das_cli.cli import app


def test_doctor_passes_clean_workspace(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "x",
            "--type",
            "odata",
            "--url",
            "https://example.com/odata/v1",
        ],
    )
    with responses.RequestsMock() as rsps:
        rsps.add(
            responses.GET,
            "https://example.com/odata/v1/$metadata",
            body="<edmx />",
            status=200,
        )
        result = cli_runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.stdout + result.stderr


def test_doctor_fails_when_source_unreachable(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "x",
            "--type",
            "odata",
            "--url",
            "https://example.invalid/odata/v1",
        ],
    )
    with responses.RequestsMock() as rsps:
        rsps.add(
            responses.GET,
            "https://example.invalid/odata/v1/$metadata",
            status=500,
        )
        result = cli_runner.invoke(app, ["doctor"])
    assert result.exit_code == 4


def test_doctor_fails_when_das_yaml_invalid(
    tmp_path: Path, cli_runner: CliRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "das.yaml").write_text("not: valid: yaml: !!!:")
    result = cli_runner.invoke(app, ["doctor"])
    assert result.exit_code == 4
