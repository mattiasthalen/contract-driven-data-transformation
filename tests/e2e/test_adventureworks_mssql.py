"""E2E: AdventureWorks (OData) extract → load into a SQL Server 2022 container.

Opt-in via `pytest -m e2e`. Requires Docker + Microsoft ODBC Driver 18.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from das_cli.cli import app


def test_adventureworks_mssql_bootstrap_extract_load(
    mssql_dest_workspace: Path, cli_runner: CliRunner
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

    extract = cli_runner.invoke(
        app,
        ["extract", "adventureworks", "--resource", "products", "--limit", "10"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    load = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert load.exit_code == 0, load.stdout + load.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(mssql_dest_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(mssql_dest_workspace / ".dlt" / "das_load_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__adventureworks"."products"')
        assert rows is not None and rows[0][0] >= 1


def test_adventureworks_mssql_idempotent_second_load(
    mssql_dest_workspace: Path, cli_runner: CliRunner
) -> None:
    """Second load with the same data must not duplicate rows.

    Exercises ADR-0019's portable change-detection on SQL Server (which lacks
    QUALIFY).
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

    cli_runner.invoke(
        app, ["extract", "adventureworks", "--resource", "products", "--limit", "10"]
    )
    second = cli_runner.invoke(app, ["load", "adventureworks", "--resource", "products"])
    assert second.exit_code == 0, second.stdout + second.stderr

    import dlt

    from das_cli.config import load_das_config
    from das_cli.pipelines.load import _build_destination

    cfg = load_das_config(mssql_dest_workspace / "das.yaml")
    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=_build_destination(cfg.target),
        pipelines_dir=str(mssql_dest_workspace / ".dlt" / "das_load_read"),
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
