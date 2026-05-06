from pathlib import Path

import duckdb
from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_bootstrap_extract_load(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    cli_runner.invoke(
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

    bootstrap = cli_runner.invoke(
        app,
        [
            "contract",
            "bootstrap",
            "adventureworks",
            "--only",
            "products",
        ],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr
    products_contract = workspace / "contracts" / "adventureworks" / "products.odcs.yaml"
    assert products_contract.is_file()

    extract = cli_runner.invoke(
        app,
        [
            "extract",
            "adventureworks",
            "--resource",
            "products",
            "--limit",
            "10",
        ],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    landing = workspace / "landing" / "adventureworks" / "products"
    assert any(landing.rglob("*.jsonl*"))

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        row = db.execute('SELECT COUNT(*) FROM "das__adventureworks".products').fetchone()
        count = row[0] if row is not None else 0
    finally:
        db.close()
    assert count >= 1, "expected at least one product row"

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        nulls = db.execute(
            'SELECT COUNT(*) FROM "das__adventureworks".products '
            "WHERE _extracted_at IS NULL OR _extracted_on IS NULL "
            "OR _loaded_at IS NULL OR _loaded_on IS NULL"
        ).fetchone()
        assert (nulls[0] if nulls else 0) == 0, "metadata columns must be NOT NULL"
    finally:
        db.close()
