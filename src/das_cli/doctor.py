"""`das doctor` checks: workspace parses, sources reachable, target writable."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import requests

from das_cli.config import load_das_config, load_source_config
from das_cli.contracts.loader import discover_sources


@dataclass(frozen=True)
class DoctorIssue:
    component: str
    message: str


def run_doctor(das_yaml_path: Path | str) -> list[DoctorIssue]:
    issues: list[DoctorIssue] = []
    p = Path(das_yaml_path)
    if not p.is_file():
        return [DoctorIssue("workspace", f"das.yaml not found at {p}")]

    try:
        cfg = load_das_config(p)
    except Exception as e:
        return [DoctorIssue("workspace", f"das.yaml invalid: {e}")]

    # Target — sanity-check known destinations. See ADR-0016.
    if cfg.target.destination == "duckdb":
        db = cfg.target.credentials.get("database")
        if not db:
            issues.append(DoctorIssue("target", "duckdb destination missing credentials.database"))
    elif cfg.target.destination == "ducklake":
        creds = cfg.target.credentials
        if not creds.get("catalog"):
            issues.append(DoctorIssue("target", "ducklake destination missing credentials.catalog"))
        if not creds.get("storage"):
            issues.append(DoctorIssue("target", "ducklake destination missing credentials.storage"))
    elif cfg.target.destination == "delta":
        # See ADR-0017.
        if not cfg.target.credentials.get("bucket_url"):
            issues.append(DoctorIssue("target", "delta destination missing credentials.bucket_url"))

    # Each source: parse _source.yml, ping the spec URL.
    contracts_root = (p.parent / cfg.contracts.root).resolve()
    for src in discover_sources(contracts_root):
        try:
            scfg = load_source_config(src.path / "_source.yml")
        except Exception as e:
            issues.append(DoctorIssue(f"source/{src.name}", f"_source.yml invalid: {e}"))
            continue

        if scfg.type == "sql":
            # See ADR-0018: lightweight URL + driver-importability check.
            from sqlalchemy.engine.url import make_url

            try:
                url = make_url(scfg.endpoint)
            except Exception as e:
                issues.append(
                    DoctorIssue(
                        f"source/{src.name}",
                        f"sql endpoint URL did not parse: {e}",
                    )
                )
                continue
            try:
                url.get_dialect().import_dbapi()
            except ImportError as e:
                issues.append(
                    DoctorIssue(
                        f"source/{src.name}",
                        f"sql driver for dialect '{url.drivername}' not importable: {e}",
                    )
                )
            except Exception as e:
                # Some dialects validate further on dbapi() (e.g., odbc driver string).
                issues.append(
                    DoctorIssue(
                        f"source/{src.name}",
                        f"sql driver for dialect '{url.drivername}' check failed: {e}",
                    )
                )
            continue

        spec_url = scfg.spec.metadata_url or scfg.spec.swagger_url
        if spec_url:
            try:
                resp = requests.get(spec_url, timeout=10)
                if resp.status_code >= 400:
                    issues.append(
                        DoctorIssue(
                            f"source/{src.name}",
                            f"spec URL {spec_url} returned {resp.status_code}",
                        )
                    )
            except requests.RequestException as e:
                issues.append(DoctorIssue(f"source/{src.name}", f"spec URL unreachable: {e}"))

    return issues
