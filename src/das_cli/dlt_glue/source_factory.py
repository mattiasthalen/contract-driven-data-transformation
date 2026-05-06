"""Build dlt resources for P1 from `_source.yml` + ODCS contracts.

See ADR-0003: P1 blob pattern.
See ADR-0013: das.endpoint for HTTP source resolution.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import dlt
from dlt.sources.helpers.rest_client import RESTClient  # type: ignore[attr-defined]

from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.das_endpoint import (
    DasEndpoint,
    build_paginator,
    resolve_endpoint,
)
from das_cli.contracts.loader import LoadedContract
from das_cli.models.source_yml import SourceConfig
from das_cli.progress import ProgressHandle

_HTTP_SOURCE_TYPES = {"odata", "openapi", "rest"}


class UnknownSourceTypeError(ValueError):
    """Raised when `_source.yml.type` doesn't have a builder."""


def _auth_headers(scfg: SourceConfig) -> dict[str, str]:
    extras = scfg.auth.model_extra or {}
    if scfg.auth.type == "bearer":
        token = extras.get("token", "")
        return {"Authorization": f"Bearer {token}"} if token else {}
    if scfg.auth.type == "api_key":
        key = extras.get("key", "")
        header = extras.get("header", "X-API-Key")
        return {header: key} if key else {}
    return {}


def _limit_gen(gen: Iterator[dict[str, Any]], n: int) -> Iterator[dict[str, Any]]:
    """Yield at most `n` items from `gen`."""
    for i, item in enumerate(gen):
        if i >= n:
            return
        yield item


def _data_selector(response_path: str | None) -> str | None:
    """Convert `das.endpoint.response_path` to dlt's `data_selector`.

    `null` → `None` (bare array). `$.<key>` → `<key>`.
    """
    if response_path is None:
        return None
    return response_path[2:]  # strip leading "$."


def _make_http_resource(
    *,
    base_url: str,
    endpoint: DasEndpoint,
    resource_name: str,
    cursor_field: str | None,
    auth_headers: dict[str, str],
    limit: int | None = None,
    progress_handle: ProgressHandle | None = None,
) -> Any:
    @dlt.resource(  # type: ignore[misc,call-overload,untyped-decorator]
        name=resource_name,
        write_disposition="append",
        columns={"_data": {"data_type": "json", "nullable": False}},
        primary_key=None,
    )
    def _gen() -> Iterator[dict[str, Any]]:
        # See ADR-0003: blob pattern.
        merged_headers = {**auth_headers, **endpoint.headers}
        client = RESTClient(base_url=base_url, headers=merged_headers)
        paginator = build_paginator(endpoint.pagination)
        data_selector = _data_selector(endpoint.response_path)

        def _raw_items() -> Iterator[dict[str, Any]]:
            for page in client.paginate(
                path=endpoint.path,
                params=dict(endpoint.query_params) or None,
                paginator=paginator,
                data_selector=data_selector,
            ):
                for item in page:
                    yield {"_data": item}

        source = _raw_items()
        if limit is not None:
            source = _limit_gen(source, limit)
        if progress_handle is not None:
            source = progress_handle.wrap(resource_name, source)
        yield from source

    return _gen


def _build_http_resources(
    scfg: SourceConfig,
    contracts: list[LoadedContract],
    *,
    source_name: str,
    limit: int | None = None,
    progress_handle: ProgressHandle | None = None,
) -> list[Any]:
    base_url = scfg.endpoint.rstrip("/")
    auth_headers = _auth_headers(scfg)
    out: list[Any] = []
    for contract in contracts:
        endpoint = resolve_endpoint(contract, source_type=scfg.type)
        resource = _make_http_resource(
            base_url=base_url,
            endpoint=endpoint,
            resource_name=contract.resource_name,
            cursor_field=get_das_value(contract.contract.custom_properties, "das.cursor"),
            auth_headers=auth_headers,
            limit=limit,
            progress_handle=progress_handle,
        )
        out.append(resource)
    return out


def build_extract_resources(
    scfg: SourceConfig,
    contracts: list[LoadedContract],
    *,
    source_name: str,
    limit: int | None = None,
    progress_handle: ProgressHandle | None = None,
) -> list[Any]:
    """Build a list of dlt resources for P1 extraction."""
    if scfg.type in _HTTP_SOURCE_TYPES:
        return _build_http_resources(
            scfg,
            contracts,
            source_name=source_name,
            limit=limit,
            progress_handle=progress_handle,
        )
    raise UnknownSourceTypeError(f"No P1 builder for source type '{scfg.type}'")
