"""Typer CLI entrypoint for das-cli."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated

import typer

from das_cli import __version__

app = typer.Typer(
    name="das",
    help="Contract-driven DAS-layer ingestion CLI built on dlt.",
    no_args_is_help=True,
    add_completion=False,
)


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit(code=0)


@app.callback()
def _root(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Print das-cli version and exit.",
        ),
    ] = False,
    config: Annotated[
        Path | None,
        typer.Option("--config", help="Path to das.yaml (default: ./das.yaml)."),
    ] = None,
    target: Annotated[
        str | None,
        typer.Option("--target", help="Override target.credentials.database."),
    ] = None,
    landing: Annotated[
        str | None,
        typer.Option("--landing", help="Override landing.bucket_url."),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    quiet: Annotated[bool, typer.Option("--quiet", "-q")] = False,
    no_color: Annotated[bool, typer.Option("--no-color")] = False,
) -> None:
    """das — contract-driven DAS ingestion."""
    # Apply --target / --landing as env-var injection so Jinja templates pick them up.
    # See ADR-0009: dlt config via Python objects.
    if target is not None:
        os.environ["DAS_TARGET_DB"] = target
    if landing is not None:
        os.environ["DAS_LANDING_URL"] = landing
    if verbose:
        os.environ["RUNTIME__LOG_LEVEL"] = "DEBUG"
    if no_color:
        os.environ["NO_COLOR"] = "1"

    ctx.ensure_object(dict)
    ctx.obj["config_path"] = config or Path("das.yaml")
    ctx.obj["quiet"] = quiet
    ctx.obj["verbose"] = verbose


DAS_YAML_TEMPLATE = """\
target:
  destination: duckdb
  credentials:
    database: "{{ env_var('DAS_TARGET_DB', './das.duckdb') }}"

landing:
  bucket_url: "{{ env_var('DAS_LANDING_URL', './landing') }}"
  credentials: {}

contracts:
  root: ./contracts

dataset:
  prefix: das

defaults:
  write_disposition: append
  change_detection: row_hash
  schema_contract:
    tables: freeze
    columns: freeze
    data_type: freeze
"""

GITIGNORE_TEMPLATE = """\
.dlt/
landing/
das.duckdb
*.duckdb.wal
"""


@app.command()
def init(
    force: Annotated[bool, typer.Option("--force", help="Overwrite existing das.yaml")] = False,
) -> None:
    """Scaffold a das-cli workspace in the current directory."""
    from das_cli.exit_codes import GENERIC
    from das_cli.output import die, info, success

    cwd = Path.cwd()
    das_yaml = cwd / "das.yaml"
    if das_yaml.exists() and not force:
        die(f"das.yaml already exists at {das_yaml}. Use --force to overwrite.", code=GENERIC)

    das_yaml.write_text(DAS_YAML_TEMPLATE)
    info(f"wrote {das_yaml.relative_to(cwd)}")

    contracts_dir = cwd / "contracts"
    contracts_dir.mkdir(exist_ok=True)
    (contracts_dir / ".gitkeep").touch()
    info(f"created {contracts_dir.relative_to(cwd)}/")

    gitignore = cwd / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(GITIGNORE_TEMPLATE)
        info(f"wrote {gitignore.relative_to(cwd)}")

    success("workspace initialized")
