"""E2E: AdventureWorks (OData) extract → load into a Postgres container.

Opt-in via `pytest -m e2e`. Requires Docker.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_postgres_bootstrap_extract_load(
    postgres_workspace: Path, cli_runner: CliRunner
) -> None:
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
        ["contract", "bootstrap", "adventureworks", "--only", "products"],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr
    products_contract = (
        postgres_workspace / "contracts" / "adventureworks" / "products.odcs.yaml"
    )
    assert products_contract.is_file()

    extract = cli_runner.invoke(
        app,
        ["extract", "adventureworks", "--resource", "products", "--limit", "10"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    landing = postgres_workspace / "landing" / "adventureworks" / "products"
    assert any(landing.rglob("*.jsonl*"))

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(postgres_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(postgres_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__adventureworks"."products"')
        assert rows is not None and rows[0][0] >= 1, "expected at least one product row"
        nulls = c.execute_sql(
            'SELECT COUNT(*) FROM "das__adventureworks"."products" '
            'WHERE "_extracted_at" IS NULL OR "_extracted_on" IS NULL '
            'OR "_loaded_at" IS NULL OR "_loaded_on" IS NULL'
        )
        assert nulls is not None and nulls[0][0] == 0


def test_adventureworks_postgres_idempotent_second_load(
    postgres_workspace: Path, cli_runner: CliRunner
) -> None:
    """Second load with no new data must not append duplicate rows.

    Exercises the dialect-portable change-detection query (ADR-0019) end-to-end.
    """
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
    cli_runner.invoke(app, ["contract", "bootstrap", "adventureworks", "--only", "products"])
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    first = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert first.exit_code == 0, first.stdout + first.stderr

    # Re-extract the same window, then re-load. Change-detection should drop every row.
    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    second = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert second.exit_code == 0, second.stdout + second.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(postgres_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(postgres_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql(
            'SELECT COUNT(*), COUNT(DISTINCT _row_hash) '
            'FROM "das__adventureworks"."products"'
        )
        assert rows is not None
        total, distinct = rows[0]
        assert total == distinct, (
            f"second load appended duplicates: total={total} distinct_hashes={distinct}"
        )
