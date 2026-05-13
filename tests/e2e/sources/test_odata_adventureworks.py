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
        named_row = db.execute(
            'SELECT COUNT(*) FROM "das__adventureworks".products WHERE name IS NOT NULL'
        ).fetchone()
        named = named_row[0] if named_row is not None else 0
    finally:
        db.close()
    assert 1 <= count <= 10, f"row count {count} outside (0, --limit=10]"
    assert named >= 1, "expected at least one product with a non-null name"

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


def test_adventureworks_irregular_plural_addresses(
    workspace: Path, cli_runner: CliRunner
) -> None:
    """Regression: issue #61 — Address → /Addresses (not /Addresss).

    Bootstraps the addresses resource against the live AdventureWorks OData
    feed and extracts a small page. If this fails with a 404, the EntitySet
    name was not captured from $metadata OR the heuristic regressed.
    """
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
            "address",
        ],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr

    extract = cli_runner.invoke(
        app,
        [
            "extract",
            "adventureworks",
            "--resource",
            "address",
            "--limit",
            "5",
        ],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    landing = workspace / "landing" / "adventureworks" / "address"
    assert any(landing.rglob("*.jsonl*")), "no JSONL files landed; extract path resolution failed"

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "address"])
    assert load.exit_code == 0, load.stdout + load.stderr

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        row = db.execute('SELECT COUNT(*) FROM "das__adventureworks".address').fetchone()
        count = row[0] if row is not None else 0
    finally:
        db.close()
    assert 1 <= count <= 5, f"row count {count} outside (0, --limit=5]"
