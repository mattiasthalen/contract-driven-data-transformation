"""Build dlt resources for P1 from `_source.yml` + ODCS contracts.

See ADR-0003: P1 blob pattern.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import dlt
from dlt.sources.helpers.rest_client import RESTClient  # type: ignore[attr-defined]
from dlt.sources.helpers.rest_client.paginators import (
    BasePaginator,
    JSONLinkPaginator,
)

from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.loader import LoadedContract
from das_cli.models.source_yml import SourceConfig
from das_cli.progress import ProgressHandle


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


def _odata_path_for(contract: LoadedContract) -> str:
    """Resolve the OData entity-set path for a resource.

    Uses the type name from `das.spec_ref` if present, else the resource name
    title-cased (best-effort).
    """
    spec_ref = get_das_value(contract.contract.custom_properties, "das.spec_ref")
    if spec_ref and isinstance(spec_ref, dict):
        type_name = spec_ref.get("type")
        if type_name:
            # OData entity sets are typically pluralized PascalCase. Use the
            # type name + 's' as a default; user can override path resolution
            # by editing `das.spec_ref` later.
            return f"/{type_name}s"
    return f"/{contract.resource_name}"


def _limit_gen(gen: Iterator[dict[str, Any]], n: int) -> Iterator[dict[str, Any]]:
    """Yield at most `n` items from `gen`."""
    for i, item in enumerate(gen):
        if i >= n:
            return
        yield item


def _build_odata_resources(
    scfg: SourceConfig,
    contracts: list[LoadedContract],
    *,
    source_name: str,
    limit: int | None = None,
    progress_handle: ProgressHandle | None = None,
) -> list[Any]:
    base_url = scfg.endpoint.rstrip("/")
    headers = _auth_headers(scfg)

    out: list[Any] = []
    for contract in contracts:
        path = _odata_path_for(contract)
        resource = _make_odata_resource(
            base_url=base_url,
            path=path,
            resource_name=contract.resource_name,
            cursor_field=get_das_value(contract.contract.custom_properties, "das.cursor"),
            headers=headers,
            limit=limit,
            progress_handle=progress_handle,
        )
        out.append(resource)
    return out


def _make_odata_resource(
    *,
    base_url: str,
    path: str,
    resource_name: str,
    cursor_field: str | None,
    headers: dict[str, str],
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
        client = RESTClient(base_url=base_url, headers=headers)
        # OData uses @odata.nextLink for full-URL pagination.
        # JSONLinkPaginator follows the full next URL directly.
        # data_selector="value" extracts the OData value array; paginate()
        # returns PageData (a list of extracted items), not the raw Response.
        paginator: BasePaginator = JSONLinkPaginator(
            next_url_path="@odata.nextLink",
        )

        def _raw_items() -> Iterator[dict[str, Any]]:
            for page in client.paginate(
                path=path,
                paginator=paginator,
                data_selector="value",
            ):
                # page is PageData (a list of the extracted items)
                for item in page:
                    yield {"_data": item}

        source = _raw_items()
        if limit is not None:
            source = _limit_gen(source, limit)
        if progress_handle is not None:
            source = progress_handle.wrap(resource_name, source)
        yield from source

    return _gen


def build_extract_resources(
    scfg: SourceConfig,
    contracts: list[LoadedContract],
    *,
    source_name: str,
    limit: int | None = None,
    progress_handle: ProgressHandle | None = None,
) -> list[Any]:
    """Build a list of dlt resources for P1 extraction."""
    if scfg.type == "odata":
        return _build_odata_resources(
            scfg,
            contracts,
            source_name=source_name,
            limit=limit,
            progress_handle=progress_handle,
        )
    if scfg.type in {"openapi", "rest"}:
        # v0.1: openapi/rest reuse the OData builder. Real REST endpoint resolution and
        # paginator selection is deferred to v0.2 (see ADR-0006 for the deferral rationale).
        return _build_odata_resources(
            scfg,
            contracts,
            source_name=source_name,
            limit=limit,
            progress_handle=progress_handle,
        )
    raise UnknownSourceTypeError(f"No P1 builder for source type '{scfg.type}'")
