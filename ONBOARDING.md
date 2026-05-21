# Onboarding — das-cli

A guide for getting productive in this repo. Open it in Claude Code, or read
it top to bottom on your first day.

## What this project is

das-cli (`das-layer` on PyPI, CLI command `das`) is a **contract-driven
ingestion tool** for the raw→staging boundary, built on
[dlt](https://dlthub.com/). It lands raw source data into a compressed JSONL
landing zone, then promotes it into a contract-enforced warehouse (DuckDB,
DuckLake, or Delta).

The core idea: **ODCS v3 contracts are the single source of truth** for
schema, types, and keys. Schemas are *frozen and projected*, never inferred
at load time. das-cli is scoped to the DAS layer — lossless landing and
contract-projected staging. It is *not* an ELT/modeling tool; business logic
belongs in layers above (dbt, SQLMesh).

The pipeline runs in two phases per ingest:

- **P1 — land:** extract raw records into `./landing/`, hive-partitioned by
  extract date. Each row is a lossless `_data: json` blob.
- **P2 — promote:** project the JSONL blobs into contract-enforced staging
  tables. Append-only with row-hash change detection.

Start with the [README](README.md) for the user-facing picture, then this
file for the contributor picture.

## Setup

Requires **Python 3.12+** and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                          # create .venv and install all deps + dev tools
uv run pre-commit install        # wire up the pre-commit hooks
```

That's it — no containers needed for unit/integration work. The e2e suite
needs network access (and, for the SQL sources, Docker via testcontainers).

## Everyday commands

```bash
uv run pytest                       # unit + integration (e2e excluded by default)
uv run pytest -m e2e                # opt-in e2e; hits public AdventureWorks/Northwind APIs
uv run pytest tests/unit/test_row_hash.py   # a single file
uv run pre-commit run --all-files   # ruff lint + format + mypy, the way CI runs it
uv run mypy                         # type-check src + tests (strict mode)
uv run das --help                   # run the CLI from source
```

`pytest` defaults to `-m 'not e2e'` (see `pyproject.toml`), so the e2e tests
are opt-in everywhere except CI on `main`.

## Repo layout

```
src/das_cli/
├── cli.py              # Typer entrypoint — all `das` subcommands
├── config.py           # workspace config (das.yaml) loading
├── doctor.py           # `das doctor` environment checks
├── bootstrap/          # contract bootstrap per source kind (odata, openapi, sql, filesystem)
├── contracts/          # ODCS v3 model, loader, validator, writer, diff, das.* custom properties
├── dlt_glue/           # the bridge to dlt — source/schema factories, file readers, landing fs
├── models/             # pydantic models for das.yaml and _source.yml
└── pipelines/          # P1 extract, P2 load, row-hash + change detection

tests/
├── unit/               # fast, isolated; mirrors src/ layout
├── integration/        # CLI + pipeline tests, real DuckDB, no network
└── e2e/                # opt-in; real public APIs and testcontainers

docs/
├── adrs/               # Architecture Decision Records — why it's built this way
└── superpowers/        # specs (what's planned/shipped) and plans (how it's built)
```

## How to learn *why* — ADRs

This repo records significant architectural choices as **Architecture
Decision Records** in `docs/adrs/` (MADR format, numbered sequentially).
There are ~29 of them, and they are the fastest way to understand the
design. Code that embodies an ADR carries a `# See ADR-NNNN:` pointer
comment — follow those.

Good starting ADRs:

- **ADR-0002** — the two-pipeline (P1/P2) architecture
- **ADR-0003** — the P1 `_data: json` blob pattern
- **ADR-0004** — append-only loads with row-hash change detection
- **ADR-0005** — the ODCS contract + `_source.yml` split
- **ADR-0012** — schema/contract freeze on ingest

See `docs/adrs/README.md` for the full index.

## Conventions that matter

**ADR lifecycle (read `CLAUDE.md` in full).** ADRs harden at the main-branch
boundary. On a feature branch they are free to evolve — add, edit, renumber,
split, merge. **Once merged to main, the Context and Decision sections are
immutable**; the only in-place edit allowed is the Status field, and
renumbering is forbidden. To change a merged decision, write a *new*
superseding ADR and flip the old one's status. File a new ADR for any
change with alternatives worth recording (new dependency, destination,
pipeline phase, contract format, schema-enforcement change); skip ADRs for
bug fixes and behavior-preserving refactors.

**Commits.** Conventional Commits with a scope — e.g. `fix(load): ...`,
`feat(load): ...`, `test(e2e): ...`, `docs(adr): ...`, `style(test): ...`.

**Code style.** `ruff` (line length 100, lint rules `E,F,I,N,UP,B,SIM,RUF`)
and `mypy --strict` are both enforced by pre-commit and CI. Pointer-to-ADR
comments are the one kind of comment encouraged liberally; otherwise keep
comments sparse.

**Tests.** New code gets tests in the matching layer. `tests/unit/` mirrors
`src/`. Network- or container-dependent tests go in `tests/e2e/` behind the
`e2e` marker.

## CI

`.github/workflows/ci.yml` runs three jobs on every PR:

- **lint** — `pre-commit run --all-files` (ruff + mypy)
- **test** — `pytest tests/unit tests/integration` on Python 3.12 and 3.13
- **e2e** — full e2e suite; runs on `main` pushes, or on a PR if it carries
  the `e2e` label

Before opening a PR, run `uv run pre-commit run --all-files` and
`uv run pytest` locally — that's the lint + test gate. If your change
touches an OData/SQL/Delta edge, add the `e2e` label to the PR so the e2e
job runs against it.

## First contribution checklist

1. `uv sync && uv run pre-commit install`
2. `uv run pytest` — confirm a green baseline
3. Branch off `main`; make your change with tests
4. If you change architectural behavior, read the relevant ADR(s) first —
   and write or update one if the change warrants it (see `CLAUDE.md`)
5. `uv run pre-commit run --all-files` until clean
6. Open a PR with a Conventional Commit title; add the `e2e` label if an
   edge test should cover it

## Where to go next

- [`README.md`](README.md) — what das-cli does and how to use it
- [`CLAUDE.md`](CLAUDE.md) — the full ADR lifecycle policy and project rules
- [`docs/adrs/`](docs/adrs/) — why it's built this way
- [`docs/superpowers/specs/`](docs/superpowers/specs/) — design specs
- [`docs/superpowers/plans/`](docs/superpowers/plans/) — implementation plans
