"""Tests for the load pre-count helper."""

from __future__ import annotations

import gzip
from pathlib import Path

from das_cli.pipelines.load import count_landing_rows


def test_counts_plain_jsonl(tmp_path: Path) -> None:
    rdir = tmp_path / "products"
    rdir.mkdir()
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n{"x":3}\n')
    assert count_landing_rows(str(tmp_path), {}, "products") == 3


def test_counts_gzipped_jsonl(tmp_path: Path) -> None:
    rdir = tmp_path / "orders"
    rdir.mkdir()
    with gzip.open(rdir / "a.jsonl.gz", "wt") as fh:
        fh.write('{"x":1}\n{"x":2}\n')
    assert count_landing_rows(str(tmp_path), {}, "orders") == 2


def test_counts_across_multiple_files(tmp_path: Path) -> None:
    rdir = tmp_path / "customers"
    rdir.mkdir()
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n')
    with gzip.open(rdir / "b.jsonl.gz", "wt") as fh:
        fh.write('{"x":3}\n')
    assert count_landing_rows(str(tmp_path), {}, "customers") == 3


def test_skips_blank_lines(tmp_path: Path) -> None:
    rdir = tmp_path / "x"
    rdir.mkdir()
    (rdir / "a.jsonl").write_text('{"x":1}\n\n{"x":2}\n\n')
    assert count_landing_rows(str(tmp_path), {}, "x") == 2


def test_returns_zero_for_missing_dir(tmp_path: Path) -> None:
    assert count_landing_rows(str(tmp_path), {}, "does_not_exist") == 0


def test_returns_zero_for_empty_dir(tmp_path: Path) -> None:
    rdir = tmp_path / "empty"
    rdir.mkdir()
    assert count_landing_rows(str(tmp_path), {}, "empty") == 0
