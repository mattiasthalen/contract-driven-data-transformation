from pathlib import Path

import yaml
from typer.testing import CliRunner

from das_cli.cli import app


def test_source_add_creates_source_yml(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    result = cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "adventureworks",
            "--type",
            "odata",
            "--url",
            "https://demodata.grapecity.com/adventureworks/odata/v1",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr

    src = workspace / "contracts" / "adventureworks" / "_source.yml"
    assert src.is_file()
    raw = yaml.safe_load(src.read_text())
    assert raw["type"] == "odata"
    assert raw["endpoint"] == "https://demodata.grapecity.com/adventureworks/odata/v1"
    assert raw["spec"]["kind"] == "odata"
    assert raw["spec"]["metadata_url"].endswith("$metadata")
    assert raw["auth"]["type"] == "none"


def test_source_add_with_bearer_auth(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    result = cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "northwind",
            "--type",
            "openapi",
            "--url",
            "https://demodata.grapecity.com/northwind/api/v1",
            "--auth",
            "bearer",
        ],
    )
    assert result.exit_code == 0
    raw = yaml.safe_load((workspace / "contracts" / "northwind" / "_source.yml").read_text())
    assert raw["auth"]["type"] == "bearer"
    assert raw["auth"]["token"] == "{{ env_var('NORTHWIND__TOKEN') }}"


def test_source_add_refuses_existing_source(workspace: Path, cli_runner: CliRunner) -> None:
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
            "https://e/x",
        ],
    )
    result = cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "x",
            "--type",
            "odata",
            "--url",
            "https://e/x",
        ],
    )
    assert result.exit_code != 0


def test_source_add_unknown_type_rejected(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    result = cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "x",
            "--type",
            "weird",
            "--url",
            "https://e/x",
        ],
    )
    assert result.exit_code != 0


def test_source_add_normalizes_source_name_for_env_var(
    workspace: Path, cli_runner: CliRunner
) -> None:
    cli_runner.invoke(app, ["init"])
    result = cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "my-source",
            "--type",
            "openapi",
            "--url",
            "https://e/x",
            "--auth",
            "bearer",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    raw = yaml.safe_load(
        (workspace / "contracts" / "my-source" / "_source.yml").read_text()
    )
    assert raw["auth"]["token"] == "{{ env_var('MY_SOURCE__TOKEN') }}"
