"""Integration tests for the DuckDB-vectorized load path (local Delta, no Fabric).

See ADR-0028.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import pytest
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


@pytest.mark.xfail(
    strict=True,
    reason=(
        "ADR-0028 section 4.2 replay scenario: the Python path's first Delta "
        "write registers `_dlt_load_id` and `_dlt_id` as NOT NULL columns in "
        "the Delta schema (dlt's normal append-pipeline behaviour). The "
        "DuckDB path yields Arrow batches without those columns, so the "
        "follow-up incremental load fails Delta NOT NULL validation. Real "
        "production upgrade path hits this too - the resource builder must "
        "either project null `_dlt_load_id`/`_dlt_id` columns or the Delta "
        "schema needs to be relaxed before the cross-path replay can land. "
        "Remove this xfail once the divergence is closed."
    ),
)
def test_hash_replay_python_then_duckdb_then_noop(
    delta_workspace: Path,
    cli_runner: CliRunner,
) -> None:
    """Replay scenario from ADR-0028 section 4.2.

    1. Load once with the Python path (forces old-style hash to land in Delta).
    2. Load again with the DuckDB path (every row appears "new" because hash
       bytes differ; the new hash bytes land - every PK gets one new row).
    3. Load a third time with the DuckDB path (no-op - hashes match).
    """
    src = delta_workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)
    landing = delta_workspace / "landing"
    _write_landing(landing, [{"ProductId": 1, "Name": "Widget", "Price": "1.0000"}])

    from deltalake import DeltaTable

    from das_cli.cli import app
    from das_cli.pipelines import load as load_mod

    # Step 1 - force the python path by patching the dispatch with a scoped
    # MonkeyPatch (so undoing it does NOT also undo `delta_workspace`'s chdir
    # and env-var setup, which use the outer test-scoped monkeypatch).
    dispatch_patch = pytest.MonkeyPatch()
    try:
        dispatch_patch.setattr(
            load_mod, "_build_load_resource", load_mod._build_load_resource_python
        )
        result1 = cli_runner.invoke(app, ["load", "x"])
        assert result1.exit_code == 0, result1.output
    finally:
        dispatch_patch.undo()

    # Step 2 - now the duckdb path runs
    result2 = cli_runner.invoke(app, ["load", "x"])
    assert result2.exit_code == 0, result2.output

    dt = DeltaTable(str(delta_workspace / "das_delta" / "das__x" / "products"))
    after_replay = dt.to_pyarrow_table().to_pylist()
    # Expect two rows for product_id=1 (Python-written + DuckDB-rewritten)
    pk_1_rows_after_replay = [r for r in after_replay if r["product_id"] == 1]
    assert len(pk_1_rows_after_replay) == 2, (
        f"expected 2 rows post-replay, got {len(pk_1_rows_after_replay)}: "
        f"{pk_1_rows_after_replay}"
    )

    # Step 3 - third load is a no-op
    result3 = cli_runner.invoke(app, ["load", "x"])
    assert result3.exit_code == 0, result3.output
    dt2 = DeltaTable(str(delta_workspace / "das_delta" / "das__x" / "products"))
    after_noop = dt2.to_pyarrow_table().to_pylist()
    pk_1_rows_after_noop = [r for r in after_noop if r["product_id"] == 1]
    assert len(pk_1_rows_after_noop) == 2, (
        f"expected 2 rows post-noop (no growth), got "
        f"{len(pk_1_rows_after_noop)}: {pk_1_rows_after_noop}"
    )
