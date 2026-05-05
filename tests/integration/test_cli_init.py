from pathlib import Path

import yaml
from typer.testing import CliRunner

from das_cli.cli import app


def test_init_creates_das_yaml_and_dirs(workspace: Path, cli_runner: CliRunner) -> None:
    result = cli_runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.stdout + result.stderr

    assert (workspace / "das.yaml").is_file()
    assert (workspace / "contracts").is_dir()
    assert (workspace / ".gitignore").is_file()

    raw = yaml.safe_load((workspace / "das.yaml").read_text())
    assert raw["target"]["destination"] == "duckdb"
    assert raw["landing"]["bucket_url"].startswith("{{ env_var")


def test_init_refuses_when_das_yaml_exists(workspace: Path, cli_runner: CliRunner) -> None:
    (workspace / "das.yaml").write_text("# placeholder")
    result = cli_runner.invoke(app, ["init"])
    assert result.exit_code != 0
    assert "exists" in (result.stdout + result.stderr).lower()


def test_init_force_overwrites(workspace: Path, cli_runner: CliRunner) -> None:
    (workspace / "das.yaml").write_text("# placeholder")
    result = cli_runner.invoke(app, ["init", "--force"])
    assert result.exit_code == 0
    raw = yaml.safe_load((workspace / "das.yaml").read_text())
    assert raw["target"]["destination"] == "duckdb"
