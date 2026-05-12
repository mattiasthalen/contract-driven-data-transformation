"""Discover files under a filesystem source's endpoint and emit ODCS contracts.

See ADR-0022: filesystem source type.
"""

from __future__ import annotations

import csv as _csv
from pathlib import Path

from das_cli.bootstrap.naming import snake_case
from das_cli.contracts.loader import LoadedContract
from das_cli.contracts.odcs import (
    CustomProperty,
    OdcsContract,
    OdcsInfo,
    OdcsProperty,
    OdcsSchema,
)
from das_cli.models.source_yml import SourceConfig


def bootstrap_filesystem_contracts(
    scfg: SourceConfig,
    *,
    source_name: str,
) -> list[LoadedContract]:
    """Walk `scfg.endpoint` and emit one ODCS contract per discoverable file.

    Plan #1 supports CSV only. Excel/XML/QVD discovery lands in follow-up PRs.
    Local paths only at the moment; blob endpoints (`az://`, `s3://`) require
    fsspec wiring and are deferred to a follow-up.
    """
    endpoint = scfg.endpoint
    if endpoint.startswith(("s3://", "gs://", "az://")):
        raise NotImplementedError(
            "Bootstrap from blob endpoints is not yet supported. "
            "Mirror the files locally and re-run, or write contracts by hand."
        )

    root = Path(endpoint).expanduser()
    if not root.is_dir():
        raise FileNotFoundError(f"Filesystem source endpoint not found: {root}")

    out: list[LoadedContract] = []
    for path in sorted(root.iterdir()):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix == ".csv":
            out.append(_build_csv_contract(path, source_name=source_name))
        # excel/xml/qvd dispatch lands in their follow-up plans under ADR-0022.
    return out


def _build_csv_contract(file_path: Path, *, source_name: str) -> LoadedContract:
    resource_name = snake_case(file_path.stem)

    columns = _read_csv_header(file_path)
    properties = [
        OdcsProperty(name=col, logicalType="string") for col in columns
    ]

    spec_ref_value = {
        "kind": "filesystem",
        "format": "csv",
        "path": file_path.name,
    }

    contract = OdcsContract(
        apiVersion="v3.0.0",
        kind="DataContract",
        id=f"{source_name}.{resource_name}",
        name=resource_name,
        version="0.1.0",
        status="draft",
        info=OdcsInfo(title=resource_name, owner="data-platform"),
        schema=[
            OdcsSchema(
                name=resource_name,
                physicalName=resource_name,
                physicalType="table",
                properties=properties,
            )
        ],
        customProperties=[
            CustomProperty(property="das.spec_ref", value=spec_ref_value)
        ],
    )

    return LoadedContract(
        path=Path(f"{resource_name}.odcs.yaml"),
        resource_name=resource_name,
        contract=contract,
    )


def _read_csv_header(file_path: Path) -> list[str]:
    """Return the header row of a CSV file; empty list if the file is empty."""
    with file_path.open("r", encoding="utf-8", newline="") as fh:
        reader = _csv.reader(fh)
        try:
            header = next(reader)
        except StopIteration:
            return []
    return [col.strip() for col in header if col.strip()]
