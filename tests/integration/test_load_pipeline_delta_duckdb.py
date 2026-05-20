"""Integration tests for the DuckDB-vectorized load path (local Delta, no Fabric).

See ADR-0028.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from typer.testing import CliRunner

CONTRACT = """\
apiVersion: v3.0.2
kind: DataContract
id: x.products
name: products
version: 1.0.0
status: active
schema:
  - name: products
    physicalName: products
    properties:
      - name: ProductId
        physicalName: ProductId
        logicalType: integer
        required: true
        primaryKey: true
      - name: Name
        physicalName: Name
        logicalType: string
        required: true
      - name: Price
        physicalName: Price
        logicalType: number
        physicalType: decimal(18,4)
"""

SOURCE_YML = """\
name: x
type: sql
"""


def _write_landing(landing: Path, records: list[dict[str, Any]]) -> None:
    out_dir = landing / "x" / "products" / "_extracted_on=2026-05-19"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = (
        "\n".join(
            json.dumps({"_data": r, "_dlt_load_id": "1700000000", "_dlt_id": f"id-{i}"})
            for i, r in enumerate(records)
        )
        + "\n"
    )
    with gzip.open(out_dir / "1.1.jsonl.gz", "wt") as f:
        f.write(payload)


def test_duckdb_path_first_load_writes_all_rows(
    delta_workspace: Path, cli_runner: CliRunner
) -> None:
    """First load over an empty Delta destination: every projected row appears."""
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)

    landing = delta_workspace / "landing"
    _write_landing(
        landing,
        [
            {"ProductId": 1, "Name": "Widget", "Price": "12.3400"},
            {"ProductId": 2, "Name": "Gadget", "Price": "99.9900"},
        ],
    )

    from das_cli.cli import app

    result = cli_runner.invoke(app, ["load", "x"])
    assert result.exit_code == 0, result.output

    from deltalake import DeltaTable

    dt = DeltaTable(str(delta_workspace / "das_delta" / "das__x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    df_sorted = sorted(df, key=lambda r: r["product_id"])
    assert [r["product_id"] for r in df_sorted] == [1, 2]
    assert df_sorted[0]["name"] == "Widget"
    assert "_row_hash" in df_sorted[0]
    assert "_extracted_at" in df_sorted[0]
    assert "_loaded_at" in df_sorted[0]


def test_duckdb_path_second_load_no_changes_is_noop(
    delta_workspace: Path, cli_runner: CliRunner
) -> None:
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"

    _write_landing(landing, [{"ProductId": 1, "Name": "A", "Price": "1.0000"}])
    from das_cli.cli import app

    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    _write_landing(landing, [{"ProductId": 1, "Name": "A", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    from deltalake import DeltaTable

    dt = DeltaTable(str(delta_workspace / "das_delta" / "das__x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    assert len([r for r in df if r["product_id"] == 1]) == 1


def test_duckdb_path_mutated_row_appears_once(
    delta_workspace: Path, cli_runner: CliRunner
) -> None:
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"

    from das_cli.cli import app

    _write_landing(landing, [{"ProductId": 1, "Name": "Widget", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    _write_landing(landing, [{"ProductId": 1, "Name": "Widget2", "Price": "1.0000"}])
    assert cli_runner.invoke(app, ["load", "x"]).exit_code == 0

    from deltalake import DeltaTable

    dt = DeltaTable(str(delta_workspace / "das_delta" / "das__x" / "products"))
    df = dt.to_pyarrow_table().to_pylist()
    pk_1_rows = [r for r in df if r["product_id"] == 1]
    assert len(pk_1_rows) == 2
    assert {r["name"] for r in pk_1_rows} == {"Widget", "Widget2"}
