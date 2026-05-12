"""fsspec-based landing access. See ADR-0020.

A small URL-agnostic surface used by P1 (post-run row counting,
`reset_extract_state`) and P2 (`_iter_landing`, `count_landing_rows`) so the
same code path serves local paths and abfss URLs.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

_CLOUD_PREFIXES = ("abfss://", "abfs://", "s3://", "gs://", "az://")


def is_cloud_url(url: str) -> bool:
    """True if the URL is a remote scheme handled by fsspec backends."""
    return url.startswith(_CLOUD_PREFIXES)


def _abfs_storage_options(credentials: dict[str, Any]) -> dict[str, Any]:
    """Translate `landing.credentials` (das.yaml shape) into adlfs kwargs.

    See ADR-0020 for the supported keys. Service-principal mode is selected
    when `azure_client_secret` is present; otherwise we construct
    `DefaultAzureCredential` so adlfs uses the standard Azure credential
    chain (CLI login, managed identity, env vars). `azure_storage_account_key`
    and `azure_storage_sas_token` are passed through if set — primarily for
    Azurite-based tests; OneLake rejects non-AAD auth.
    """
    # Connection-string escape hatch (Azurite + emulator scenarios).  Used by
    # tests; not part of the documented public surface in ADR-0020.
    if conn := credentials.get("azure_storage_connection_string"):
        return {"connection_string": conn}

    opts: dict[str, Any] = {"account_name": credentials["azure_storage_account_name"]}
    if host := credentials.get("azure_account_host"):
        opts["account_host"] = host
    if key := credentials.get("azure_storage_account_key"):
        opts["account_key"] = key
        return opts
    if sas := credentials.get("azure_storage_sas_token"):
        opts["sas_token"] = sas
        return opts
    if credentials.get("azure_client_secret"):
        opts["tenant_id"] = credentials["azure_tenant_id"]
        opts["client_id"] = credentials["azure_client_id"]
        opts["client_secret"] = credentials["azure_client_secret"]
        return opts
    # See ADR-0020: empty client triplet => DefaultAzureCredential chain.
    from azure.identity import DefaultAzureCredential

    opts["credential"] = DefaultAzureCredential()
    return opts


def _build_fs(bucket_url: str, credentials: dict[str, Any]) -> tuple[Any, str]:
    """Return (fsspec_filesystem, normalized_root) for `bucket_url`.

    For local paths the root is the absolute path as a string. For abfss the
    root is `<container>/<path>` with the scheme and DFS endpoint stripped
    (adlfs paths are container-relative).
    """
    import fsspec

    if not is_cloud_url(bucket_url):
        fs = fsspec.filesystem("file")
        root = str(Path(bucket_url).expanduser().resolve())
        return fs, root

    if bucket_url.startswith(("abfss://", "abfs://")):
        opts = _abfs_storage_options(credentials)
        fs = fsspec.filesystem("abfs", **opts)
        no_scheme = bucket_url.split("://", 1)[1]
        if "/" in no_scheme:
            container_user, rest = no_scheme.split("/", 1)
        else:
            container_user, rest = no_scheme, ""
        container = container_user.split("@", 1)[0]
        root = f"{container}/{rest}".rstrip("/")
        return fs, root

    raise NotImplementedError(f"Unsupported landing URL scheme: {bucket_url}")


def _resolve(bucket_url: str, credentials: dict[str, Any], sub_path: str) -> tuple[Any, str]:
    fs, root = _build_fs(bucket_url, credentials)
    sp = sub_path.strip("/")
    target = f"{root}/{sp}" if sp else root
    return fs, target


def _list_jsonl(fs: Any, base: str) -> list[str]:
    try:
        files = fs.find(base)
    except (FileNotFoundError, OSError):
        return []
    return sorted(f for f in files if f.endswith(".jsonl") or f.endswith(".jsonl.gz"))


def _iter_lines(fs: Any, fpath: str) -> Iterator[bytes]:
    with fs.open(fpath, "rb") as raw:
        if fpath.endswith(".gz"):
            with gzip.GzipFile(fileobj=raw) as gzfh:
                yield from gzfh
        else:
            yield from raw


def iter_records(
    bucket_url: str, credentials: dict[str, Any], sub_path: str
) -> Iterator[dict[str, Any]]:
    """Yield decoded JSON records from every `*.jsonl[.gz]` under sub_path."""
    fs, base = _resolve(bucket_url, credentials, sub_path)
    for fpath in _list_jsonl(fs, base):
        for raw_line in _iter_lines(fs, fpath):
            line = raw_line.strip()
            if not line:
                continue
            yield json.loads(line)


def count_rows(bucket_url: str, credentials: dict[str, Any], sub_path: str) -> int:
    """Count newline-delimited records (skipping blank lines) under sub_path."""
    fs, base = _resolve(bucket_url, credentials, sub_path)
    total = 0
    for fpath in _list_jsonl(fs, base):
        for raw_line in _iter_lines(fs, fpath):
            if raw_line.strip():
                total += 1
    return total


def remove_subpaths(bucket_url: str, credentials: dict[str, Any], sub_paths: list[str]) -> None:
    """Recursively remove each `sub_path` under bucket_url, if it exists."""
    fs, root = _build_fs(bucket_url, credentials)
    for sp in sub_paths:
        target = f"{root}/{sp.strip('/')}"
        if fs.exists(target):
            fs.rm(target, recursive=True)
