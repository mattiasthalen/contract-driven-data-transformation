"""Live abfss integration test for landing_fs (ADR-0020).

Gated on `AZURITE_CONNECTION_STRING` so CI skips it. To run locally:

    docker run --rm -d -p 10000:10000 mcr.microsoft.com/azure-storage/azurite \\
        azurite-blob --blobHost 0.0.0.0
    export AZURITE_CONNECTION_STRING=$(cat <<EOF
DefaultEndpointsProtocol=http;\\
AccountName=devstoreaccount1;\\
AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;\\
BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;
EOF
)
    uv run pytest tests/integration/test_landing_fs_abfss.py

Exercises the abfs filesystem branch of `landing_fs._build_fs` plus
iter_records / count_rows / remove_subpaths against a live emulator. dlt's
end-to-end abfss round-trip is verified manually against OneLake — see
ADR-0020 Consequences for the recipe.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import uuid
from collections.abc import Generator

import pytest

from das_cli.pipelines import landing_fs

AZURITE_CONNECTION_STRING = os.environ.get("AZURITE_CONNECTION_STRING")

pytestmark = pytest.mark.skipif(
    not AZURITE_CONNECTION_STRING,
    reason="set AZURITE_CONNECTION_STRING to run live abfss tests against Azurite",
)


@pytest.fixture()
def abfss_workspace() -> Generator[tuple[str, dict[str, str], str], None, None]:
    """Returns (bucket_url, credentials, container_name) with a fresh container.

    The container is created (and cleaned up) via adlfs.
    """
    import fsspec

    credentials = {"azure_storage_connection_string": AZURITE_CONNECTION_STRING or ""}
    container = f"das-test-{uuid.uuid4().hex[:8]}"
    fs = fsspec.filesystem("abfs", connection_string=AZURITE_CONNECTION_STRING)
    fs.mkdir(container)
    bucket_url = f"abfss://{container}@devstoreaccount1.dfs.core.windows.net/"
    try:
        yield bucket_url, credentials, container
    finally:
        with contextlib.suppress(Exception):
            fs.rm(container, recursive=True)


def test_iter_records_over_abfss(abfss_workspace: tuple[str, dict[str, str], str]) -> None:
    bucket_url, creds, container = abfss_workspace
    import fsspec

    fs = fsspec.filesystem("abfs", connection_string=AZURITE_CONNECTION_STRING)
    fs.makedirs(f"{container}/src/products", exist_ok=True)
    with fs.open(f"{container}/src/products/a.jsonl", "wb") as fh:
        fh.write(b'{"x":1}\n{"x":2}\n')
    payload = (json.dumps({"x": 3}) + "\n").encode()
    with fs.open(f"{container}/src/products/b.jsonl.gz", "wb") as fh:
        fh.write(gzip.compress(payload))

    records = list(landing_fs.iter_records(bucket_url, creds, "src/products"))
    assert sorted(r["x"] for r in records) == [1, 2, 3]


def test_count_rows_over_abfss(abfss_workspace: tuple[str, dict[str, str], str]) -> None:
    bucket_url, creds, container = abfss_workspace
    import fsspec

    fs = fsspec.filesystem("abfs", connection_string=AZURITE_CONNECTION_STRING)
    fs.makedirs(f"{container}/src/orders", exist_ok=True)
    with fs.open(f"{container}/src/orders/a.jsonl", "wb") as fh:
        fh.write(b'{"x":1}\n\n{"x":2}\n')

    assert landing_fs.count_rows(bucket_url, creds, "src/orders") == 2
    assert landing_fs.count_rows(bucket_url, creds, "missing/path") == 0


def test_remove_subpaths_over_abfss(abfss_workspace: tuple[str, dict[str, str], str]) -> None:
    bucket_url, creds, container = abfss_workspace
    import fsspec

    fs = fsspec.filesystem("abfs", connection_string=AZURITE_CONNECTION_STRING)
    fs.makedirs(f"{container}/src/_dlt_loads", exist_ok=True)
    fs.makedirs(f"{container}/src/products", exist_ok=True)
    with fs.open(f"{container}/src/_dlt_loads/marker", "wb") as fh:
        fh.write(b"x")
    with fs.open(f"{container}/src/products/a.jsonl", "wb") as fh:
        fh.write(b'{"x":1}\n')

    landing_fs.remove_subpaths(
        bucket_url,
        creds,
        ["src/_dlt_pipeline_state", "src/_dlt_loads", "src/_dlt_version"],
    )

    assert not fs.exists(f"{container}/src/_dlt_loads")
    # Table-data path must survive: ADR-0002 / ADR-0019.
    assert fs.exists(f"{container}/src/products/a.jsonl")
