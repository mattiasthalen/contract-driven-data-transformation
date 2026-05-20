"""Unit tests for the fsspec-backed landing reader."""

from __future__ import annotations

import gzip
from pathlib import Path

import pytest
from fsspec.implementations.local import LocalFileSystem

from das_cli.dlt_glue.landing_fs import (
    count_landing_records,
    iter_landing_records,
    landing_fs,
    list_landing_files,
)
from das_cli.models.das_yaml import LandingConfig


def _local_landing(tmp_path: Path) -> LandingConfig:
    return LandingConfig(bucket_url=str(tmp_path), credentials={})


def test_landing_fs_local_returns_localfs(tmp_path: Path) -> None:
    fs, root = landing_fs(_local_landing(tmp_path))
    assert isinstance(fs, LocalFileSystem)
    assert Path(root) == tmp_path.resolve()


def test_landing_fs_azure_returns_adlfs() -> None:
    # adlfs's AzureBlobFileSystem constructor does not perform a network call.
    pytest.importorskip("adlfs")
    from adlfs import AzureBlobFileSystem

    landing = LandingConfig(
        bucket_url="abfss://lake@acct.dfs.core.windows.net/landing",
        credentials={"auth": "default"},
    )
    fs, _root = landing_fs(landing)
    assert isinstance(fs, AzureBlobFileSystem)


def test_count_plain_jsonl(tmp_path: Path) -> None:
    rdir = tmp_path / "src1" / "products"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n{"x":3}\n')
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="products") == 3


def test_count_gzipped_jsonl(tmp_path: Path) -> None:
    rdir = tmp_path / "src1" / "orders"
    rdir.mkdir(parents=True)
    with gzip.open(rdir / "a.jsonl.gz", "wt") as fh:
        fh.write('{"x":1}\n{"x":2}\n')
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="orders") == 2


def test_count_across_multiple_files(tmp_path: Path) -> None:
    rdir = tmp_path / "src1" / "customers"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n')
    with gzip.open(rdir / "b.jsonl.gz", "wt") as fh:
        fh.write('{"x":3}\n')
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="customers") == 3


def test_count_skips_blank_lines(tmp_path: Path) -> None:
    rdir = tmp_path / "src1" / "x"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n\n{"x":2}\n\n')
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="x") == 2


def test_count_zero_for_missing_resource(tmp_path: Path) -> None:
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="nope") == 0


def test_count_zero_for_empty_resource(tmp_path: Path) -> None:
    (tmp_path / "src1" / "empty").mkdir(parents=True)
    assert count_landing_records(_local_landing(tmp_path), source="src1", resource="empty") == 0


def test_iter_records_yields_dicts(tmp_path: Path) -> None:
    rdir = tmp_path / "src1" / "t"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n')
    rows = list(iter_landing_records(_local_landing(tmp_path), source="src1", resource="t"))
    assert rows == [{"x": 1}, {"x": 2}]


def test_iter_records_handles_partitioned_layout(tmp_path: Path) -> None:
    # Mirrors ADR-0013: bucket_url/<source>/<table>/_extracted_on=YYYY-MM-DD/<file>
    rdir = tmp_path / "src1" / "products" / "_extracted_on=2026-05-12"
    rdir.mkdir(parents=True)
    (rdir / "1.0.jsonl").write_text('{"id":1}\n')
    rows = list(iter_landing_records(_local_landing(tmp_path), source="src1", resource="products"))
    assert rows == [{"id": 1}]


def test_list_landing_files_local_sorted_basenames(tmp_path: Path) -> None:
    rdir = tmp_path / "s" / "r" / "_extracted_on=2026-05-20"
    rdir.mkdir(parents=True)
    for name in ("2.0.jsonl.gz", "1.0.jsonl.gz"):
        with gzip.open(rdir / name, "wt") as fh:
            fh.write('{"x":1}\n')
    files = list_landing_files(_local_landing(tmp_path), source="s", resource="r")
    assert [Path(f).name for f in files] == ["1.0.jsonl.gz", "2.0.jsonl.gz"]
    assert all(Path(f).is_absolute() for f in files)


def test_list_landing_files_local_excludes_plain_jsonl(tmp_path: Path) -> None:
    """The DuckDB path reads with compression='gzip' — only .jsonl.gz must be listed."""
    rdir = tmp_path / "s" / "r"
    rdir.mkdir(parents=True)
    (rdir / "plain.jsonl").write_text('{"x":1}\n')
    with gzip.open(rdir / "z.jsonl.gz", "wt") as fh:
        fh.write('{"x":1}\n')
    files = list_landing_files(_local_landing(tmp_path), source="s", resource="r")
    assert [Path(f).name for f in files] == ["z.jsonl.gz"]


def test_list_landing_files_empty_for_missing_resource(tmp_path: Path) -> None:
    assert list_landing_files(_local_landing(tmp_path), source="s", resource="nope") == []


def test_list_landing_files_azure_reconstructs_abfss_urls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Azure landing: fsspec resolves the recursive glob and returns adlfs-form
    paths; we rebuild full abfss:// URLs because DuckDB's azure reader cannot
    expand a `**` glob itself. See ADR-0028."""
    from das_cli.dlt_glue import landing_fs as lf_mod

    class _FakeFS:
        def glob(self, pattern: str) -> list[str]:
            return [
                "ws/lh/Files/landing/x/products/_extracted_on=2026-05-20/2.0.jsonl.gz",
                "ws/lh/Files/landing/x/products/_extracted_on=2026-05-20/1.0.jsonl.gz",
            ]

    monkeypatch.setattr(lf_mod, "landing_fs", lambda landing: (_FakeFS(), "ws/lh/Files/landing"))
    landing = LandingConfig(
        bucket_url="abfss://ws@onelake.dfs.fabric.microsoft.com/lh/Files/landing",
        credentials={"auth": "default"},
    )
    files = list_landing_files(landing, source="x", resource="products")
    base = "abfss://ws@onelake.dfs.fabric.microsoft.com/lh/Files/landing"
    assert files == [
        f"{base}/x/products/_extracted_on=2026-05-20/1.0.jsonl.gz",
        f"{base}/x/products/_extracted_on=2026-05-20/2.0.jsonl.gz",
    ]
