"""Tests for landing_fs.  Local paths exercise the production code path;
abfss URL handling is exercised by the credentials/URL translators and by
the live Azurite integration test in tests/integration/test_landing_fs_abfss.py.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from das_cli.pipelines import landing_fs


def test_is_cloud_url_recognizes_abfss() -> None:
    assert landing_fs.is_cloud_url("abfss://c@a.dfs.core.windows.net/x")
    assert landing_fs.is_cloud_url("abfs://c@a.dfs.core.windows.net/x")
    assert landing_fs.is_cloud_url("s3://b/x")
    assert landing_fs.is_cloud_url("gs://b/x")
    assert landing_fs.is_cloud_url("az://b/x")


def test_is_cloud_url_rejects_local() -> None:
    assert not landing_fs.is_cloud_url("/tmp/landing")
    assert not landing_fs.is_cloud_url("./landing")
    assert not landing_fs.is_cloud_url("file:///tmp/landing")


def test_abfs_storage_options_service_principal() -> None:
    opts = landing_fs._abfs_storage_options(
        {
            "azure_storage_account_name": "myacct",
            "azure_tenant_id": "tid",
            "azure_client_id": "cid",
            "azure_client_secret": "secret",
        }
    )
    assert opts == {
        "account_name": "myacct",
        "tenant_id": "tid",
        "client_id": "cid",
        "client_secret": "secret",
    }


def test_abfs_storage_options_account_key() -> None:
    opts = landing_fs._abfs_storage_options(
        {
            "azure_storage_account_name": "devstoreaccount1",
            "azure_storage_account_key": "key123",
            "azure_account_host": "http://127.0.0.1:10000/devstoreaccount1",
        }
    )
    assert opts == {
        "account_name": "devstoreaccount1",
        "account_host": "http://127.0.0.1:10000/devstoreaccount1",
        "account_key": "key123",
    }


def test_abfs_storage_options_sas_token() -> None:
    opts = landing_fs._abfs_storage_options(
        {"azure_storage_account_name": "a", "azure_storage_sas_token": "sas"}
    )
    assert opts == {"account_name": "a", "sas_token": "sas"}


def test_abfs_storage_options_connection_string() -> None:
    opts = landing_fs._abfs_storage_options(
        {"azure_storage_connection_string": "DefaultEndpointsProtocol=http;..."}
    )
    assert opts == {"connection_string": "DefaultEndpointsProtocol=http;..."}


def test_abfs_storage_options_default_credential_chain() -> None:
    """No client_secret / account_key / sas → DefaultAzureCredential."""
    with patch("azure.identity.DefaultAzureCredential") as cred_cls:
        cred_obj = object()
        cred_cls.return_value = cred_obj
        opts = landing_fs._abfs_storage_options({"azure_storage_account_name": "a"})
    assert opts == {"account_name": "a", "credential": cred_obj}


@pytest.mark.parametrize(
    ("url", "expected_root"),
    [
        ("abfss://c@a.dfs.core.windows.net/foo/bar", "c/foo/bar"),
        ("abfss://c@a.dfs.core.windows.net/", "c"),
        ("abfss://c@a.dfs.core.windows.net", "c"),
        (
            "abfss://container@onelake.dfs.fabric.microsoft.com/lh.Lakehouse/Tables",
            "container/lh.Lakehouse/Tables",
        ),
    ],
)
def test_abfss_url_parsing(url: str, expected_root: str) -> None:
    with (
        patch.object(landing_fs, "_abfs_storage_options", return_value={}),
        patch("fsspec.filesystem") as fs_factory,
    ):
        _, root = landing_fs._build_fs(url, {})
    assert root == expected_root
    fs_factory.assert_called_once_with("abfs")


def test_local_build_fs_resolves_root(tmp_path: Path) -> None:
    fs, root = landing_fs._build_fs(str(tmp_path), {})
    assert fs.protocol == ("file", "local")
    assert root == str(tmp_path.resolve())


def test_iter_records_local(tmp_path: Path) -> None:
    rdir = tmp_path / "src" / "products"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n{"x":2}\n')
    with gzip.open(rdir / "b.jsonl.gz", "wt") as fh:
        fh.write('{"x":3}\n\n{"x":4}\n')
    records = list(landing_fs.iter_records(str(tmp_path), {}, "src/products"))
    assert sorted(r["x"] for r in records) == [1, 2, 3, 4]


def test_iter_records_skips_non_jsonl_files(tmp_path: Path) -> None:
    rdir = tmp_path / "src" / "products"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n')
    (rdir / "noise.txt").write_text("ignore me\n")
    records = list(landing_fs.iter_records(str(tmp_path), {}, "src/products"))
    assert [r["x"] for r in records] == [1]


def test_iter_records_returns_nothing_for_missing(tmp_path: Path) -> None:
    assert list(landing_fs.iter_records(str(tmp_path), {}, "no/such/path")) == []


def test_count_rows_local(tmp_path: Path) -> None:
    rdir = tmp_path / "src" / "orders"
    rdir.mkdir(parents=True)
    (rdir / "a.jsonl").write_text('{"x":1}\n\n{"x":2}\n')
    assert landing_fs.count_rows(str(tmp_path), {}, "src/orders") == 2


def test_remove_subpaths_local(tmp_path: Path) -> None:
    (tmp_path / "src" / "_dlt_loads").mkdir(parents=True)
    (tmp_path / "src" / "_dlt_pipeline_state").mkdir(parents=True)
    (tmp_path / "src" / "products").mkdir(parents=True)
    (tmp_path / "src" / "_dlt_loads" / "marker").write_text("x")
    (tmp_path / "src" / "products" / "data.jsonl").write_text('{"x":1}\n')

    landing_fs.remove_subpaths(
        str(tmp_path),
        {},
        ["src/_dlt_pipeline_state", "src/_dlt_loads", "src/_dlt_version"],
    )

    assert not (tmp_path / "src" / "_dlt_loads").exists()
    assert not (tmp_path / "src" / "_dlt_pipeline_state").exists()
    # Table data must survive — ADR-0002, ADR-0019.
    assert (tmp_path / "src" / "products" / "data.jsonl").exists()


def test_remove_subpaths_ignores_missing(tmp_path: Path) -> None:
    landing_fs.remove_subpaths(str(tmp_path), {}, ["does/not/exist"])  # no raise


def test_build_fs_rejects_unimplemented_cloud_scheme() -> None:
    """s3:// is recognized as cloud but not yet wired up; should raise rather
    than silently fall through to the local branch."""
    with pytest.raises(NotImplementedError, match="Unsupported landing URL scheme"):
        landing_fs._build_fs("s3://b/foo", {})


def test_iter_records_propagates_to_fsspec_when_cloud() -> None:
    """For abfss URLs, _build_fs uses fsspec.filesystem('abfs', ...).
    Validate the credentials translator + URL parser interplay.
    """
    captured: dict[str, Any] = {}

    class DummyFS:
        def find(self, base: str) -> list[str]:
            captured["base"] = base
            return []

    def fake_filesystem(name: str, **kwargs: Any) -> DummyFS:
        captured["name"] = name
        captured["kwargs"] = kwargs
        return DummyFS()

    with patch("fsspec.filesystem", side_effect=fake_filesystem):
        result = list(
            landing_fs.iter_records(
                "abfss://ctr@acct.dfs.core.windows.net/root",
                {
                    "azure_storage_account_name": "acct",
                    "azure_tenant_id": "t",
                    "azure_client_id": "c",
                    "azure_client_secret": "s",
                },
                "src/orders",
            )
        )

    assert result == []
    assert captured["name"] == "abfs"
    assert captured["kwargs"] == {
        "account_name": "acct",
        "tenant_id": "t",
        "client_id": "c",
        "client_secret": "s",
    }
    assert captured["base"] == "ctr/root/src/orders"


def test_iter_records_decodes_gzip_from_arbitrary_fs() -> None:
    """Verify the gzip decode path with a MemoryFileSystem (not local LocalFileSystem)."""
    import fsspec

    mem = fsspec.filesystem("memory")
    base = "/mem-test"
    mem.makedirs(base + "/products", exist_ok=True)
    with mem.open(base + "/products/a.jsonl.gz", "wb") as fh:
        payload = (json.dumps({"x": 1}) + "\n" + json.dumps({"x": 2}) + "\n").encode()
        fh.write(gzip.compress(payload))

    with patch.object(landing_fs, "_build_fs", return_value=(mem, base)):
        recs = list(landing_fs.iter_records("memory://", {}, "products"))

    assert [r["x"] for r in recs] == [1, 2]
