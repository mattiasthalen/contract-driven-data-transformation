"""Unit tests for small helpers in pipelines/load.py."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pyarrow as pa

from das_cli.pipelines.load import _append_constant_columns, _is_delta_table_not_found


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


def test_is_delta_table_not_found_recognizes_empty_log_segment() -> None:
    """On first load against OneLake, delta_scan on the not-yet-created target
    raises a delta-kernel "No files in log segment" error — it must be treated
    as table-not-found so the wrapper falls back to the first-load SQL."""
    exc = OSError(
        "IO Error: DeltaKernel GenericError (5): Generic delta kernel error: "
        "No files in log segment"
    )
    assert _is_delta_table_not_found(exc) is True


def test_is_delta_table_not_found_recognizes_path_does_not_exist() -> None:
    assert (
        _is_delta_table_not_found(OSError("InvalidTableLocationError: Path does not exist")) is True
    )


def test_is_delta_table_not_found_false_for_real_io_error() -> None:
    """Stay narrow: a genuine connectivity failure must not be swallowed."""
    exc = OSError("IO Error: connection reset by peer while reading delta log")
    assert _is_delta_table_not_found(exc) is False
