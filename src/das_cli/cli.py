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


source_app = typer.Typer(name="source", help="Manage source connections.")
app.add_typer(source_app)


_VALID_SOURCE_TYPES = {"odata", "openapi", "rest", "sql", "filesystem"}
_VALID_AUTH_TYPES = {"none", "bearer", "basic", "api_key"}


def _source_yml_template(source_type: str, url: str, auth_type: str) -> str:
    auth_block = "  type: none"
    if auth_type == "bearer":
        token_env = "TOKEN"
        auth_block = f"  type: bearer\n" f"  token: \"{{{{ env_var('{token_env}') }}}}\""
    elif auth_type == "basic":
        auth_block = (
            "  type: basic\n"
            "  username: \"{{ env_var('USERNAME') }}\"\n"
            "  password: \"{{ env_var('PASSWORD') }}\""
        )
    elif auth_type == "api_key":
        auth_block = "  type: api_key\n" "  key: \"{{ env_var('API_KEY') }}\""

    spec = ""
    if source_type == "odata":
        spec = "spec:\n" "  kind: odata\n" f"  metadata_url: {url.rstrip('/')}/$metadata\n"
    elif source_type in {"openapi", "rest"}:
        spec = "spec:\n" "  kind: openapi\n" f"  swagger_url: {url.rstrip('/')}/swagger.json\n"
    else:
        spec = "spec:\n  kind: none\n"

    return (
        f"type: {source_type}\n"
        f"endpoint: {url}\n"
        f"{spec}"
        f"auth:\n{auth_block}\n"
        f"ownership:\n  team: data-platform\n"
    )


@source_app.command("add")
def source_add(
    name: Annotated[str, typer.Argument(help="Source name (becomes contracts/<name>/).")],
    type_: Annotated[
        str, typer.Option("--type", help="Source type (odata|openapi|rest|sql|filesystem).")
    ],
    url: Annotated[str, typer.Option("--url", help="Source endpoint URL.")],
    auth: Annotated[
        str, typer.Option("--auth", help="Auth type (none|bearer|basic|api_key).")
    ] = "none",
) -> None:
    """Scaffold contracts/<name>/_source.yml."""
    from das_cli.exit_codes import GENERIC, USAGE
    from das_cli.output import die, info, success

    if type_ not in _VALID_SOURCE_TYPES:
        die(f"Unknown --type '{type_}'. Choose from: {sorted(_VALID_SOURCE_TYPES)}", code=USAGE)
    if auth not in _VALID_AUTH_TYPES:
        die(f"Unknown --auth '{auth}'. Choose from: {sorted(_VALID_AUTH_TYPES)}", code=USAGE)

    src_dir = Path("contracts") / name
    if src_dir.exists():
        die(f"Source already exists at {src_dir}", code=GENERIC)

    src_dir.mkdir(parents=True, exist_ok=False)
    (src_dir / "_source.yml").write_text(_source_yml_template(type_, url, auth))
    info(f"wrote {src_dir}/_source.yml")
    success(f"source '{name}' added")


@app.command()
def validate(ctx: typer.Context) -> None:
    """Validate das.yaml + every contract under contracts/."""
    from das_cli.contracts.validator import validate_workspace
    from das_cli.exit_codes import OK, VALIDATION_FAILURE
    from das_cli.output import success, warn

    config_path: Path = ctx.obj["config_path"] if ctx.obj else Path("das.yaml")
    issues = validate_workspace(config_path)

    if not issues:
        success("workspace valid")
        raise typer.Exit(code=OK)

    for issue in issues:
        warn(f"{issue.path}: {issue.message}")
    raise typer.Exit(code=VALIDATION_FAILURE)


@app.command()
def doctor(ctx: typer.Context) -> None:
    """Check connectivity, auth, and target writability."""
    from das_cli.doctor import run_doctor
    from das_cli.exit_codes import DOCTOR_FAILURE, OK
    from das_cli.output import success, warn

    config_path: Path = ctx.obj["config_path"] if ctx.obj else Path("das.yaml")
    issues = run_doctor(config_path)

    if not issues:
        success("workspace healthy")
        raise typer.Exit(code=OK)

    for issue in issues:
        warn(f"{issue.component}: {issue.message}")
    raise typer.Exit(code=DOCTOR_FAILURE)
