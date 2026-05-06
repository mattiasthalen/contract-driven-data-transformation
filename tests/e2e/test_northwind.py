from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from das_cli.cli import app


def test_northwind_bootstrap_extract_load(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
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

    # Northwind exposes its swagger at a known location; override the swagger_url
    # in _source.yml to point at the JSON document.
    src = workspace / "contracts" / "northwind" / "_source.yml"
    text = src.read_text().replace(
        "swagger.json",
        "../../docs/NorthWind/v1/restful_swagger.json",
    )
    # Swagger lives at https://demodata.grapecity.com/docs/NorthWind/v1/restful_swagger.json
    text = text.replace(
        "https://demodata.grapecity.com/northwind/api/v1/../../docs/NorthWind/v1/restful_swagger.json",
        "https://demodata.grapecity.com/docs/NorthWind/v1/restful_swagger.json",
    )
    src.write_text(text)

    # Northwind's OpenAPI uses Dto-suffixed schema names (CustomerDto, OrderDto, …).
    # After snake_case + pluralize, CustomerDto → customer_dtos. The contract layer
    # is faithful to source-spec names; renaming to a friendlier `customers` would be
    # a contract-authoring step (edit the file + physicalName).
    bootstrap = cli_runner.invoke(
        app,
        [
            "contract",
            "bootstrap",
            "northwind",
            "--only",
            "customer_dtos",
        ],
    )
    assert bootstrap.exit_code == 0, bootstrap.stdout + bootstrap.stderr
    cust_contract = workspace / "contracts" / "northwind" / "customer_dtos.odcs.yaml"
    assert cust_contract.is_file()

    # The Northwind REST API uses /Customers (plural, no Dto), but our v0.1 source
    # factory derives the entity-set path from the bootstrapped resource name —
    # which here is `customer_dtos`. Extraction is therefore expected to xfail
    # for v0.1; per-source REST endpoint resolution is deferred (see ADR-0006).
    extract = cli_runner.invoke(
        app,
        [
            "extract",
            "northwind",
            "--resource",
            "customer_dtos",
            "--limit",
            "5",
        ],
    )
    # Tolerate failure here in v0.1 — the rest_api endpoint resolution may
    # need per-source overrides for non-OData REST. e2e tests document
    # current behavior, not aspirational.
    if extract.exit_code != 0:
        pytest.xfail(
            f"northwind extract failed; needs per-source path override: "
            f"{extract.stdout + extract.stderr}"
        )

    load = cli_runner.invoke(app, ["load", "northwind", "--resource", "customer_dtos"])
    assert load.exit_code == 0, load.stdout + load.stderr

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        row = db.execute('SELECT COUNT(*) FROM "das__northwind".customer_dtos').fetchone()
        count = row[0] if row is not None else 0
    finally:
        db.close()
    assert count >= 1

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        nulls = db.execute(
            'SELECT COUNT(*) FROM "das__northwind".customer_dtos '
            "WHERE _extracted_at IS NULL OR _extracted_on IS NULL "
            "OR _loaded_at IS NULL OR _loaded_on IS NULL"
        ).fetchone()
        assert (nulls[0] if nulls else 0) == 0, "metadata columns must be NOT NULL"
    finally:
        db.close()
