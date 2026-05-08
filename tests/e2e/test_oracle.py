"""E2E: das against an Oracle Free container. See ADR-0018.

Opt-in via `pytest -m e2e`. Requires Docker.
"""

from __future__ import annotations

import base64
import os
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from das_cli.cli import app


def _split_sql_statements(sql: str) -> list[str]:
    """Split a SQL script into executable statements, stripping `--` line comments.

    Each statement (delimited by `;`) is stripped of full-line `--` comments,
    then trimmed. Empty statements and bare `COMMIT` keywords are skipped — the
    SQLAlchemy connection auto-commits at exit of `engine.begin()`.
    """
    out: list[str] = []
    for chunk in sql.split(";"):
        body_lines = [line for line in chunk.splitlines() if not line.strip().startswith("--")]
        body = "\n".join(body_lines).strip()
        if not body or body.upper() == "COMMIT":
            continue
        out.append(body)
    return out


@pytest.fixture(scope="module")
def oracle_url() -> Iterator[str]:
    """Spin gvenzl/oracle-free:slim-faststart, run the seed, yield a SQLAlchemy URL."""
    pytest.importorskip("testcontainers.oracle")
    from testcontainers.oracle import OracleDbContainer

    seed_sql = (Path(__file__).parent / "fixtures" / "sql_seed_oracle.sql").read_text()

    container = OracleDbContainer("gvenzl/oracle-free:slim-faststart")
    container.start()
    try:
        url = container.get_connection_url()

        from sqlalchemy import create_engine, text

        engine = create_engine(url)
        with engine.begin() as conn:
            for stmt in _split_sql_statements(seed_sql):
                conn.execute(text(stmt))
        engine.dispose()
        yield url
    finally:
        container.stop()


def test_oracle_bootstrap_extract_load(
    workspace: Path, cli_runner: CliRunner, oracle_url: str
) -> None:
    cli_runner.invoke(app, ["init"])

    from sqlalchemy.engine.url import make_url

    parsed = make_url(oracle_url)
    user = parsed.username or ""
    password = parsed.password or ""
    clean_url = parsed.set(username=None, password=None).render_as_string(hide_password=False)

    add = cli_runner.invoke(
        app,
        ["source", "add", "demo", "--type", "sql", "--url", clean_url],
    )
    assert add.exit_code == 0, add.stdout + add.stderr

    os.environ["DEMO__USERNAME"] = user
    os.environ["DEMO__PASSWORD"] = password
    try:
        boot = cli_runner.invoke(app, ["contract", "bootstrap", "demo"])
        assert boot.exit_code == 0, boot.stdout + boot.stderr

        ext = cli_runner.invoke(app, ["extract", "demo"])
        assert ext.exit_code == 0, ext.stdout + ext.stderr

        load = cli_runner.invoke(app, ["load", "demo"])
        assert load.exit_code == 0, load.stdout + load.stderr
    finally:
        os.environ.pop("DEMO__USERNAME", None)
        os.environ.pop("DEMO__PASSWORD", None)

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        rows = db.execute('SELECT COUNT(*) FROM "das__demo".customers').fetchone()
        assert rows is not None and rows[0] == 3, rows

        order_rows = db.execute('SELECT COUNT(*) FROM "das__demo".orders').fetchone()
        assert order_rows is not None and order_rows[0] == 3, order_rows

        att = db.execute(
            'SELECT payload FROM "das__demo".attachments WHERE attachment_id = 1'
        ).fetchone()
        assert att is not None
        assert base64.b64decode(att[0]) == b"hello"
    finally:
        db.close()


def test_oracle_second_extract_uses_cursor(
    workspace: Path, cli_runner: CliRunner, oracle_url: str
) -> None:
    """Second extract pulls only rows newer than the cursor state."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine.url import make_url

    parsed = make_url(oracle_url)
    user = parsed.username or ""
    password = parsed.password or ""
    clean_url = parsed.set(username=None, password=None).render_as_string(hide_password=False)

    cli_runner.invoke(app, ["init"])
    add = cli_runner.invoke(app, ["source", "add", "demo", "--type", "sql", "--url", clean_url])
    assert add.exit_code == 0

    os.environ["DEMO__USERNAME"] = user
    os.environ["DEMO__PASSWORD"] = password
    try:
        cli_runner.invoke(app, ["contract", "bootstrap", "demo"])
        first = cli_runner.invoke(app, ["extract", "demo", "--resource", "customers"])
        assert first.exit_code == 0, first.stdout + first.stderr

        engine = create_engine(oracle_url)
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO customers (customer_id, name, created_at, updated_at) "
                    "VALUES (4, 'Margaret Hamilton', "
                    "TIMESTAMP '2026-06-01 10:00:00', TIMESTAMP '2026-06-01 10:00:00')"
                )
            )
        engine.dispose()

        second = cli_runner.invoke(app, ["extract", "demo", "--resource", "customers"])
        assert second.exit_code == 0, second.stdout + second.stderr

        load = cli_runner.invoke(app, ["load", "demo", "--resource", "customers"])
        assert load.exit_code == 0, load.stdout + load.stderr
    finally:
        os.environ.pop("DEMO__USERNAME", None)
        os.environ.pop("DEMO__PASSWORD", None)

    db = duckdb.connect(str(workspace / "test.duckdb"), read_only=True)
    try:
        rows = db.execute('SELECT COUNT(*) FROM "das__demo".customers').fetchone()
        assert rows is not None and rows[0] == 4, rows
    finally:
        db.close()
