"""Per-PK change-detection filter. See ADR-0004."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any


class ChangeDetectionFilter:
    """Yield only rows whose `_row_hash` differs from the latest hash for their PK."""

    def __init__(
        self,
        *,
        primary_key: list[str],
        latest_hash: dict[tuple[Any, ...], str],
    ) -> None:
        self.primary_key = primary_key
        self.latest_hash: dict[tuple[Any, ...], str] = dict(latest_hash)

    def __call__(self, items: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        for row in items:
            pk = tuple(row[k] for k in self.primary_key)
            new_hash = row["_row_hash"]
            if self.latest_hash.get(pk) != new_hash:
                self.latest_hash[pk] = new_hash
                yield row


def load_latest_hash_from_duckdb(
    *,
    db_path: str,
    dataset: str,
    table: str,
    primary_key: list[str],
) -> dict[tuple[Any, ...], str]:
    """Query DuckDB for the latest `_row_hash` per primary key.

    Returns an empty dict if the table doesn't exist yet (first load).
    """
    import duckdb  # local import keeps this module testable without duckdb in unit context

    pk_cols = ", ".join(f'"{c}"' for c in primary_key)
    sql = f"""
    SELECT {pk_cols}, _row_hash
    FROM "{dataset}"."{table}"
    QUALIFY ROW_NUMBER() OVER (PARTITION BY {pk_cols} ORDER BY _dlt_load_id DESC) = 1
    """
    conn = duckdb.connect(db_path, read_only=True)
    try:
        try:
            rows = conn.execute(sql).fetchall()
        except duckdb.CatalogException:
            return {}
        out: dict[tuple[Any, ...], str] = {}
        for row in rows:
            pk = tuple(row[: len(primary_key)])
            out[pk] = row[-1]
        return out
    finally:
        conn.close()
