from pathlib import Path

import dlt
import yaml as _yaml
from typer.testing import CliRunner

from das_cli.cli import app


def test_northwind_ducklake_bootstrap_extract_load(
    ducklake_workspace: Path, cli_runner: CliRunner
) -> None:
    cli_runner.invoke(
        app,
        [
            "source",
            "add",
            "northwind",
            "--type",
            "openapi",
            "--url",
            "https://demodata.grapecity.com/northwind/api/v1",
        ],
    )

    # Same swagger override the DuckDB Northwind test does.
    src = ducklake_workspace / "contracts" / "northwind" / "_source.yml"
    text = src.read_text().replace(
        "swagger.json",
        "../../docs/NorthWind/v1/restful_swagger.json",
    )
    text = text.replace(
        "https://demodata.grapecity.com/northwind/api/v1/../../docs/NorthWind/v1/restful_swagger.json",
        "https://demodata.grapecity.com/docs/NorthWind/v1/restful_swagger.json",
    )
    src.write_text(text)

    bootstrap = cli_runner.invoke(
        app,
        ["contract", "bootstrap", "northwind", "--only", "customer_dtos"],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr
    cust_contract = ducklake_workspace / "contracts" / "northwind" / "customer_dtos.odcs.yaml"
    assert cust_contract.is_file()

    cust_data = _yaml.safe_load(cust_contract.read_text())
    cps = cust_data.get("customProperties") or []
    endpoint = next((p for p in cps if p["property"] == "das.endpoint"), None)
    assert endpoint is not None, "bootstrap should have emitted das.endpoint for CustomerDto"
    assert endpoint["value"]["path"] == "/Customers", endpoint["value"]["path"]

    extract = cli_runner.invoke(
        app,
        ["extract", "northwind", "--resource", "customer_dtos", "--limit", "5"],
    )
    assert extract.exit_code == 0, extract.stdout + extract.stderr

    load = cli_runner.invoke(app, ["load", "northwind", "--resource", "customer_dtos"])
    assert load.exit_code == 0, load.stdout + load.stderr

    pipeline = dlt.pipeline(
        pipeline_name="das_load_read",
        destination=dlt.destinations.ducklake(
            credentials={  # type: ignore[arg-type]
                "catalog": f"duckdb:///{ducklake_workspace / 'test.ducklake'}",
                "storage": str(ducklake_workspace / "ducklake_data"),
            },
            enable_dataset_name_normalization=False,
        ),
        pipelines_dir=str(ducklake_workspace / ".dlt" / "pipelines_read"),
    )
    with pipeline.sql_client() as c:
        rows = c.execute_sql('SELECT COUNT(*) FROM "das__northwind".customer_dtos')
        assert rows is not None
        count = rows[0][0]
        assert count >= 1
        rows = c.execute_sql(
            'SELECT COUNT(*) FROM "das__northwind".customer_dtos '
            "WHERE _extracted_at IS NULL OR _extracted_on IS NULL "
            "OR _loaded_at IS NULL OR _loaded_on IS NULL"
        )
        assert rows is not None
        nulls = rows[0][0]
        assert nulls == 0, "metadata columns must be NOT NULL"
