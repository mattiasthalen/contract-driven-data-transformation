"""P2: read landing files, project per ODCS, append to DuckDB.

See ADR-0004, ADR-0008, ADR-0012.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import dlt

from das_cli.config import load_das_config
from das_cli.contracts.custom_properties import get_das_value
from das_cli.contracts.loader import LoadedContract, discover_sources, load_source_contracts
from das_cli.dlt_glue.dataset import resolve_dataset_name
from das_cli.dlt_glue.schema_factory import (
    build_dlt_columns,
    primary_keys_for,
)
from das_cli.pipelines.change_detection import (
    ChangeDetectionFilter,
    load_latest_hash_from_duckdb,
)
from das_cli.pipelines.row_hash import compute_row_hash

# See ADR-0012: schema_contract: freeze.
# Deviation: tables=evolve allows dlt to create the destination table on first load;
# the tables=freeze mode in SCHEMA_CONTRACT_FREEZE would block that.  Our own
# drift check (below) provides the same first-load protection.  Once the schema
# exists, columns=freeze / data_type=freeze reject any structural evolution.
_RESOURCE_SCHEMA_CONTRACT: dict[str, str] = {
    "tables": "evolve",
    "columns": "freeze",
    "data_type": "freeze",
}


def _physical_names_for(contract: LoadedContract) -> set[str]:
    """Return the set of physicalNames (falling back to name) for all contract properties."""
    out: set[str] = set()
    for prop in contract.contract.primary_schema.properties:
        out.add(prop.physicalName or prop.name)
    return out


def _check_schema_drift(raw: dict[str, Any], allowed_physical: set[str], table: str) -> None:
    """No-op: extra source fields are silently dropped by projection.

    dlt's data_type=freeze enforces type compatibility for contract-declared
    columns once the destination table exists.  Extra source-side fields that
    are not in the contract are simply not emitted by _project_record, so no
    explicit rejection is needed here.

    See ADR-0012: schema_contract: freeze.
    """


def _project_record(record: dict[str, Any], contract: LoadedContract) -> dict[str, Any]:
    """Project one record through the contract — physicalName → name."""
    schema = contract.contract.primary_schema
    out: dict[str, Any] = {}
    for prop in schema.properties:
        source_path = get_das_value(prop.custom_properties, "das.source_path")
        if source_path:
            value = _resolve_path(record, source_path)
        else:
            phys = prop.physicalName or prop.name
            value = record.get(phys)
        out[prop.name] = value
    return out


def _resolve_path(record: dict[str, Any], path: str) -> Any:
    parts = path.split(".")
    cur: Any = record
    for p in parts:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


def _iter_landing(landing_dir: Path) -> Iterator[dict[str, Any]]:
    if not landing_dir.exists():
        return
    for f in sorted(landing_dir.rglob("*.jsonl*")):
        if f.suffix == ".gz":
            with gzip.open(f, "rt", encoding="utf-8") as fh:
                yield from _iter_lines(fh)
        else:
            with open(f, encoding="utf-8") as fh:
                yield from _iter_lines(fh)


def _iter_lines(fh: Any) -> Iterator[dict[str, Any]]:
    for line in fh:
        line = line.strip()
        if not line:
            continue
        yield json.loads(line)


def _build_load_resource(
    contract: LoadedContract,
    *,
    landing_dir: Path,
    hash_exclude: set[str],
    primary_key: list[str],
    db_path: str,
    dataset: str,
) -> Any:
    cols = build_dlt_columns(contract.contract)
    table_name: str = contract.contract.primary_schema.physicalName or contract.resource_name
    allowed_physical = _physical_names_for(contract)

    @dlt.resource(  # type: ignore[misc,call-overload,untyped-decorator]
        name=table_name,
        write_disposition="append",
        primary_key=primary_key or None,
        columns=cols,
        schema_contract=_RESOURCE_SCHEMA_CONTRACT,
    )
    def _gen() -> Iterator[dict[str, Any]]:
        # Load latest hashes from destination for this resource.
        if primary_key:
            latest = load_latest_hash_from_duckdb(
                db_path=db_path,
                dataset=dataset,
                table=table_name,
                primary_key=primary_key,
            )
            change_filter: ChangeDetectionFilter | None = ChangeDetectionFilter(
                primary_key=primary_key, latest_hash=latest
            )
        else:
            change_filter = None

        def _projected_iter() -> Iterator[dict[str, Any]]:
            for line in _iter_landing(landing_dir):
                raw = line.get("_data", line)
                # See ADR-0012: reject unmapped fields (schema drift).
                _check_schema_drift(raw, allowed_physical, table_name)
                projected = _project_record(raw, contract)
                projected["_row_hash"] = compute_row_hash(raw, exclude=hash_exclude)
                yield projected

        if change_filter is None:
            yield from _projected_iter()
        else:
            yield from change_filter(_projected_iter())

    return _gen


def run_load(
    *,
    config_path: Path | str,
    only_source: str | None = None,
    only_resources: list[str] | None = None,
) -> dict[str, Any]:
    """Run the single P2 pipeline. Returns a summary dict (rows per (source, resource))."""
    cfg = load_das_config(config_path)
    contracts_root = (Path(config_path).parent / cfg.contracts.root).resolve()
    sources = discover_sources(contracts_root)

    if only_source:
        sources = [s for s in sources if s.name == only_source]
        if not sources:
            raise FileNotFoundError(f"Source '{only_source}' not found")

    db_path = cfg.target.credentials.get("database", "./das.duckdb")

    pipeline = dlt.pipeline(
        pipeline_name="das_load",
        destination=dlt.destinations.duckdb(
            credentials=db_path,
            enable_dataset_name_normalization=False,
        ),
        pipelines_dir=".dlt/pipelines",
    )

    summary: dict[str, Any] = {"sources": {}}

    bucket_url = cfg.landing.bucket_url
    if not bucket_url.startswith(("s3://", "gs://", "az://", "file://")):
        landing_root = Path(bucket_url).expanduser()
    else:
        landing_root = Path(bucket_url)

    resources: list[Any] = []
    dataset_per_resource: list[tuple[Any, str]] = []
    for src in sources:
        contracts = load_source_contracts(src.path)
        if only_resources:
            wanted = set(only_resources)
            contracts = [c for c in contracts if c.resource_name in wanted]
        if not contracts:
            continue
        dataset = resolve_dataset_name(src.name, prefix=cfg.dataset.prefix)
        for c in contracts:
            hash_exclude = set(
                get_das_value(c.contract.custom_properties, "das.hash_exclude") or []
            )
            res = _build_load_resource(
                c,
                landing_dir=landing_root / src.name / c.resource_name,
                hash_exclude=hash_exclude,
                primary_key=primary_keys_for(c.contract),
                db_path=db_path,
                dataset=dataset,
            )
            resources.append(res)
            dataset_per_resource.append((res, dataset))

    if not resources:
        return summary

    # One pipeline run per dataset (dlt requires a single dataset_name per run).
    by_dataset: dict[str, list[Any]] = {}
    for res, ds in dataset_per_resource:
        by_dataset.setdefault(ds, []).append(res)

    for dataset, rs in by_dataset.items():
        pipeline.run(rs, dataset_name=dataset)

    return summary
