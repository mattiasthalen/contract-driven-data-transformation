"""Typer CLI entrypoint for das-cli."""

from __future__ import annotations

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
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Print das-cli version and exit.",
    ),
) -> None:
    """das — contract-driven DAS ingestion."""
