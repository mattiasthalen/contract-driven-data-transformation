"""Unit tests for small helpers in pipelines/load.py."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pyarrow as pa

from das_cli.pipelines.load import _append_constant_columns


def test_append_constant_columns_attaches_loaded_pair() -> None:
    batch = pa.record_batch(
        [pa.array([1, 2, 3], type=pa.int64())],
        names=["id"],
    )
    at = datetime(2026, 5, 19, 12, 30, tzinfo=UTC)
    on = date(2026, 5, 19)

    out = _append_constant_columns(batch, loaded_at=at, loaded_on=on)

    assert out.num_rows == 3
    assert out.schema.field("_loaded_at").type == pa.timestamp("us", tz="UTC")
    assert out.schema.field("_loaded_on").type == pa.date32()
    assert out.column("_loaded_at").to_pylist() == [at, at, at]
    assert out.column("_loaded_on").to_pylist() == [on, on, on]
