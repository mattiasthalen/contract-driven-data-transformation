# Restore a clean CI baseline (issue #76)

- **Date:** 2026-05-20
- **Issue:** #76 — Pre-existing test/lint failures on `main`
- **Branch:** `claude/restore-ci-baseline`, branched from `origin/main` (`7621168`)
- **Delivery:** standalone PR that closes #76, independently mergeable (not gated behind PR #75)

## Problem

`main` (`7621168`) is currently red on a full `pytest` + `ruff check` run, and
`mypy` is not a clean gate. None of this is a regression from any feature
branch — it has accumulated on `main`. Three symptom clusters, plus a fourth
root cause that let all of them reach `main` undetected.

## Root causes

### 1. Plain-mode progress renderer routes through a Rich helper

`_PlainRenderer` (in `src/das_cli/progress.py`) emits its lines via
`das_cli.output.info` / `output.warn`. Those helpers call Rich's
`Console.print` with two defaults that corrupt plain output:

- The literal prefix `[das]` is parsed as a Rich **markup tag** and swallowed.
- `highlight=True` (Rich default) auto-colours numbers, injecting ANSI even
  toward a non-TTY when colour is otherwise forced on.

Observed: `output.info("x: 50 rows")` produces `" x: \x1b[1;36m50\x1b[0m rows"`.
So the literal substring `x: 50 rows` never appears, and ANSI leaks under a
pipe. This is the single root cause behind **both** symptoms in issue #76 §1
(missing finish line + ANSI leak) and all 6 failing tests:

- `tests/unit/test_progress.py::test_plain_writes_start_and_finish_lines`
- `tests/unit/test_progress.py::test_plain_writes_failure_line_on_exception`
- `tests/unit/test_progress.py::test_plain_does_not_emit_per_record_lines`
- `tests/integration/test_cli_progress.py::test_extract_default_mode_under_pipe_emits_plain_lines`
- `tests/integration/test_extract_pipeline.py::test_extract_plain_mode_emits_per_resource_lines`
- `tests/integration/test_load_pipeline.py::test_load_plain_mode_emits_per_resource_lines`

### 2. ruff RUF043 — unescaped regex metacharacter

`tests/unit/dlt_glue/file_readers/test_xml.py:107` passes
`match="xml reader requires spec_ref.xpath"` to `pytest.raises`. The `.` is an
unescaped regex metacharacter.

### 3. mypy — 22 errors / 13 files

- ~16 are `import-untyped` noise for third-party libs without stubs:
  `openpyxl` (×6), `pyqvd` (×6), `adlfs` (×1).
- ~6 are real type mismatches, all in test files:
  - `tests/unit/test_das_endpoint.py` — `BasePaginator` internals (×3:
    `update_state` arg-type ×2, `_next_reference` attr-defined).
  - `tests/unit/test_bootstrap_sql.py` — `NUMBER` untyped-call (×2).
  - `tests/integration/test_cli_ingest.py` and
    `tests/integration/test_extract_pipeline_sql.py` — `DuckDBPyConnection`
    assigned to a `Connection`-annotated variable, then `.execute(str)`
    (×2 each).

### 4. pre-commit runs a different toolchain than CI/dev

`.pre-commit-config.yaml` pins isolated tool versions that have drifted from
the `uv`-managed toolchain:

| Tool | pre-commit pin | `uv run` / CI actual |
|------|----------------|----------------------|
| ruff | `v0.5.0`       | `0.15.12`            |
| mypy | `v1.10.0` + 6 hand-listed `additional_dependencies` | `1.20.2`, full project env |

`RUF043` did not exist in ruff `0.5.0`, so pre-commit could never flag #76 §2.
The pinned mypy runs in an isolated env with only 6 manually-curated deps, so
it sees a different error set than `uv run mypy`. Pre-commit and CI have been
two different toolchains — that is why these failures reached `main`.

## Decision

Four parts, one PR.

### Part 1 — Plain progress renderer (fix at the renderer boundary)

`_PlainRenderer` stops calling `das_cli.output` helpers. Plain mode is, by
definition, the non-Rich path (`resolve_mode` returns `"plain"` for non-TTY),
so it must not pass through Rich-formatting helpers.

`_PlainRenderer` writes literal plain text itself. Implementation: a
module-private writer that prints unstyled lines — either plain `print`
(`print(file=sys.stderr)` for the failure line) or a private
`Console(highlight=False, markup=False, ...)` that cannot inject ANSI or eat
markup. No `[das]` prefix.

Lines emitted (unchanged wording, now literal):

- `start`  → `{name}: started`  → stdout
- `done`   → `{name}: {n} rows` → stdout
- `fail`   → `{name}: FAILED after {n} rows` → stderr

`das_cli.output` itself is **not** changed — its Rich behaviour is correct for
the interactive path and changing it is broader than #76. (The `[das]`-as-
markup latent bug in `output.info` is noted but out of scope here.)

### Part 2 — ruff RUF043

`test_xml.py:107`: `match="xml reader requires spec_ref.xpath"` →
`match=r"xml reader requires spec_ref\.xpath"`.

### Part 3 — mypy clean gate

- Add `types-openpyxl` to the `dev` dependency group (real stubs published).
- Add `[[tool.mypy.overrides]]` entries with `ignore_missing_imports = true`
  for `pyqvd.*` and `adlfs.*` (no stubs published).
- Fix the ~6 real errors in test files with correct annotations or targeted
  `# type: ignore[code]` (never blanket `# type: ignore`):
  - `test_das_endpoint.py` — paginator-internals access.
  - `test_bootstrap_sql.py` — `NUMBER` untyped-call.
  - `test_cli_ingest.py`, `test_extract_pipeline_sql.py` — connection-variable
    annotation widened to accept `DuckDBPyConnection`.

### Part 4 — pre-commit == CI == dev toolchain

Rewrite `.pre-commit-config.yaml` so lint hooks invoke the `uv`-managed
toolchain, making `uv.lock` the single source of truth for versions:

- `ruff check` and `ruff format` → `local` `language: system` hooks running
  `uv run ruff ...`. Drops the `astral-sh/ruff-pre-commit` `v0.5.0` repo pin.
- `mypy` → `local` `language: system` hook running `uv run mypy .`. Drops the
  `mirrors-mypy` `v1.10.0` pin and the hand-curated `additional_dependencies`
  list (the full project env is now used).
- pytest runs in two stages:
  - **`pre-commit` stage** — `uv run pytest tests/unit -n auto` (parallelised
    via `pytest-xdist`, already a dev dependency). The unit suite is ~20s
    single-threaded; `-n auto` keeps the per-commit cost to a few seconds.
    Catches unit regressions immediately.
  - **`pre-push` stage** — `uv run pytest tests/unit tests/integration`,
    matching CI's `test` job, so integration regressions are caught before
    push.

## Alternatives considered

- **Fix `das_cli.output` globally instead of the renderer** — escape `[das]`
  and disable highlighting in every helper. Rejected: reformats *all* CLI
  output and is broader than #76 asks; the renderer boundary is the correct
  place to fix the plain path.
- **Bundle the fixes into PR #75 (duckdb branch)** — rejected: #76's goal is a
  clean baseline regardless of #75's fate; the fix must be independently
  mergeable.
- **Defer mypy (issue marks §3 lower priority)** — rejected: leaving mypy red
  means it can never become a pre-commit gate, re-opening the same drift.
- **Run the *integration* suite on every commit** — rejected: too slow per
  commit. The unit suite does run per-commit, but parallelised with `-n auto`
  to stay fast; integration stays at `pre-push`.

## Consequences

- **Positive:** `main` goes green on `pytest` + `ruff check`; `mypy` becomes a
  clean gate; pre-commit structurally cannot drift from CI again.
- **Negative:** `git commit` runs the unit suite (a few seconds with
  `-n auto`) and `git push` runs unit + integration — both slower than before.
- **Neutral:** `mypy` overrides for `pyqvd`/`adlfs` silence those imports
  permanently; if stubs are published later the overrides can be removed.

## Verification

All must pass on `claude/restore-ci-baseline`:

- `uv run pytest tests/unit tests/integration`
- `uv run ruff check .`
- `uv run mypy .`
- `uv run pre-commit run --all-files` (and a `pre-push`-stage run)
