from __future__ import annotations

import gzip
import json
from pathlib import Path

import duckdb
from typer.testing import CliRunner

from das_cli.cli import app

CONTRACT = """\
apiVersion: v3.0.0
kind: DataContract
id: x.products
name: Products
version: 0.1.0
status: draft
info: { title: Products, owner: x }
schema:
  - name: products
    physicalName: products
    physicalType: table
    properties:
      - name: product_id
        physicalName: ProductId
        logicalType: integer
        physicalType: bigint
        required: true
        primaryKey: true
      - { name: name, physicalName: Name, logicalType: string, required: true }
"""


SOURCE_YML = """\
type: odata
endpoint: https://example.com/odata/v1
spec:
  kind: odata
  metadata_url: https://example.com/odata/v1/$metadata
auth: { type: none }
"""


def _setup_workspace(workspace: Path, cli_runner: CliRunner) -> None:
    cli_runner.invoke(app, ["init"])
    src = workspace / "contracts" / "x"
    src.mkdir(parents=True, exist_ok=True)
    (src / "_source.yml").write_text(SOURCE_YML)
    (src / "products.odcs.yaml").write_text(CONTRACT)


def _write_landing(workspace: Path, records: list[dict[str, object]]) -> None:
    landing = workspace / "landing" / "x" / "products"
    landing.mkdir(parents=True, exist_ok=True)
    out = landing / "1.jsonl.gz"
    payload = "\n".join(json.dumps({"_data": r}) for r in records) + "\n"
    with gzip.open(out, "wt") as f:
        f.write(payload)


def test_load_creates_table_with_contract_schema(workspace: Path, cli_runner: CliRunner) -> None:
    _setup_workspace(workspace, cli_runner)
    _write_landing(
        workspace,
        [
            {"ProductId": 1, "Name": "A"},
            {"ProductId": 2, "Name": "B"},
        ],
    )

    result = cli_runner.invoke(app, ["load", "x"])
    assert result.exit_code == 0, result.output

    db = workspace / "test.duckdb"
    assert db.is_file()
    conn = duckdb.connect(str(db), read_only=True)
    try:
        rows = conn.execute(
            'SELECT product_id, name FROM "das__x".products ORDER BY product_id'
        ).fetchall()
        assert rows == [(1, "A"), (2, "B")]
    finally:
        conn.close()


def test_load_includes_row_hash(workspace: Path, cli_runner: CliRunner) -> None:
    _setup_workspace(workspace, cli_runner)
    _write_landing(workspace, [{"ProductId": 1, "Name": "A"}])

    result = cli_runner.invoke(app, ["load", "x"])
    assert result.exit_code == 0

    conn = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        cols = [c[0] for c in conn.execute('DESCRIBE "das__x".products').fetchall()]
    finally:
        conn.close()
    assert "_row_hash" in cols


def test_load_change_detection_suppresses_duplicate(workspace: Path, cli_runner: CliRunner) -> None:
    _setup_workspace(workspace, cli_runner)
    _write_landing(workspace, [{"ProductId": 1, "Name": "A"}])

    cli_runner.invoke(app, ["load", "x"])
    # second load with identical landing should not append duplicates
    cli_runner.invoke(app, ["load", "x"])

    conn = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        row = conn.execute('SELECT COUNT(*) FROM "das__x".products').fetchone()
        count = row[0] if row is not None else 0
    finally:
        conn.close()
    assert count == 1


def test_load_a_b_a_preserved(workspace: Path, cli_runner: CliRunner) -> None:
    _setup_workspace(workspace, cli_runner)

    _write_landing(workspace, [{"ProductId": 1, "Name": "A"}])
    cli_runner.invoke(app, ["load", "x"])

    # Replace landing with B
    landing = workspace / "landing" / "x" / "products"
    for f in landing.glob("*"):
        f.unlink()
    _write_landing(workspace, [{"ProductId": 1, "Name": "B"}])
    cli_runner.invoke(app, ["load", "x"])

    # Replace landing with A again
    for f in landing.glob("*"):
        f.unlink()
    _write_landing(workspace, [{"ProductId": 1, "Name": "A"}])
    cli_runner.invoke(app, ["load", "x"])

    conn = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        rows = conn.execute('SELECT name FROM "das__x".products ORDER BY _dlt_load_id').fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == ["A", "B", "A"]


def test_load_extra_fields_dropped_by_projection(workspace: Path, cli_runner: CliRunner) -> None:
    """Source-side fields not in the contract are silently dropped by the projection layer.

    This is by design — explicit type drift is the failing case, tested in
    test_freeze_rejects_changed_type (see tests/integration/test_schema_contract_freeze.py).
    """
    _setup_workspace(workspace, cli_runner)
    _write_landing(
        workspace,
        [
            {"ProductId": 1, "Name": "A", "ExtraField": "drift"},
        ],
    )

    result = cli_runner.invoke(app, ["load", "x"])
    # Extra fields outside the contract are dropped by projection — not an error.
    assert result.exit_code == 0, result.output
