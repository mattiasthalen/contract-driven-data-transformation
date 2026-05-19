import re

from typer.testing import CliRunner

from das_cli.cli import app

runner = CliRunner()


def test_version_flag_prints_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert re.match(r"^\d+\.\d+(\.\d+)?", result.stdout.strip()), (
        f"Expected PEP 440-style version, got: {result.stdout!r}"
    )


def test_help_flag_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "Usage:" in result.stdout
