# Filesystem source (csv + excel + xml) — design

- **Status:** Draft
- **Date:** 2026-05-08
- **Branch:** `claude/fix-issue-49-i9JV3`
- **Closes:** [#49 — Add file-based sources: csv, excel, xml](https://github.com/mattiasthalen/das-cli/issues/49)
  (umbrella over [#37 excel](https://github.com/mattiasthalen/das-cli/issues/37),
  [#38 csv](https://github.com/mattiasthalen/das-cli/issues/38),
  [#39 xml](https://github.com/mattiasthalen/das-cli/issues/39))

## Context

das-cli has shipped two source families: HTTP (OData, OpenAPI/REST — ADR-0006,
ADR-0015) and SQL (SQLAlchemy reflection — ADR-0018). The third family
listed in the v0.1 design but never built is **file-based sources**: read
local files now, blob-backed files later (#41), wrap them as dlt resources,
project through ODCS contracts.

The model already half-knows about it. `models/source_yml.py:9` defines
`SourceType = Literal["odata", "openapi", "rest", "sql", "filesystem"]`,
`cli.py:323` advertises `filesystem` in `das source add --type`'s help, and
`contracts/validator.py:172` already rejects `das.endpoint` on filesystem
contracts. None of it is wired through to bootstrap or the source factory:
`SpecKind` does not yet accept `"filesystem"`, `bootstrap/` has no
filesystem module, and `dlt_glue/source_factory.py` raises
`UnknownSourceTypeError` for it.

#49 bundles csv/excel/xml because they share the same plumbing — file-path
resolution, format dispatch, glob matching, contract bootstrap from a sample
file. Verifying each independently would mean three near-duplicate ADRs and
three parallel factory branches for the same shape. One ADR, one factory
branch, one bootstrap module, three readers. Format-specific complexity
stays inside the readers.

This design closes #49 with three formats verified end-to-end against the
DuckDB destination using local-path endpoints. Remote (blob) endpoints are
out of scope here; they unlock once #41 lands fsspec credentials.

## Goals

- Add `csv`, `excel`, and `xml` rows to the README "Verified" matrix,
  exercised against the DuckDB destination.
- Wire `_source.yml.type: filesystem` end-to-end: bootstrap (walk endpoint,
  cluster files, infer schema from a sample), extract (per-format readers
  yielding row dicts), and the existing P1 → P2 unchanged.
- Per-resource `das.spec_ref` carrying `format` plus format-specific keys,
  so one source can ingest mixed formats side-by-side.
- File one ADR (analog of ADR-0018 for SQL) so a future format addition
  (e.g. parquet, qvd) is a reader-and-spec-ref change.
- Preserve full backwards compatibility: existing OData/OpenAPI/SQL
  workspaces and contracts behave identically.

## Non-goals

- Remote endpoints (`s3://`, `az://`, `abfs://`, `gcs://`, `https://`).
  Plumbing is fsspec-ready (Excel/XML readers go through `fsspec.open_files`,
  CSV uses `dlt.sources.filesystem` which is fsspec-native), but credential
  flow lands with #41. Validator rejects `://` URIs for now with a pointer.
- Parquet, JSON Lines, ORC, Avro, QVD (#40). Each needs its own reader; the
  factory dispatch stays open for them.
- Schema *evolution* across files within a glob. Bootstrap reads one sample
  file; if later files diverge, the contract freeze (ADR-0012) flags it at
  P1 normalization. Reconciliation is the user's job.
- Compressed-file format inference beyond what `dlt.sources.filesystem`
  ships (gzip-on-csv works for free; `.csv.bz2`, `.xml.zip`, etc. defer).
- Multi-sheet Excel workbooks treated as one logical table. Each sheet
  becomes a separate contract.
- Nested-XML reconstitution as nested ODCS columns. XML records flatten one
  level; deeper structure serializes to a JSON-string column.
- `das contract diff` for filesystem sources. Re-bootstrap-and-compare is
  the natural future implementation, mirroring SQL's deferral.
- `das.query` custom-query resources (compute one resource from a
  pandas/duckdb expression over the file). Out of scope.

## Design

### `_source.yml` shape

A filesystem source declares its root location via the existing `endpoint`
field as a local path. Format and per-table file selection live on each
contract under `das.spec_ref`, not on the source.

```yaml
type: filesystem
endpoint: "./data/finance"            # local dir; remote URIs land with #41
spec:
  kind: filesystem
auth:
  type: none                          # filesystem auth is fsspec-layer (later); no-op here
ownership:
  team: data-platform
```

The OData / OpenAPI / SQL shapes are unchanged. `auth: {type: none}` is
the only valid value for v0.x — local paths need no credentials, and remote
auth waits for #41.

#### Model changes

- `models/source_yml.py`:
  - Extend `SpecKind` literal:
    `Literal["odata", "openapi", "sql", "filesystem", "none"]`.
  - `SpecConfig` gains no new fields. The existing
    `_enforce_kind_field_compatibility` model-validator already rejects
    `metadata_url` / `swagger_url` / `schemas` / `tables` / `include_views`
    when `kind != <matching kind>`; extend the rule so
    `kind == "filesystem"` rejects all of those (filesystem carries no
    source-level config — everything is per-resource).
  - `SourceType` literal needs no change; `"filesystem"` already included
    (`models/source_yml.py:9`).

#### Contract validator changes

`contracts/validator.py:172` already rejects `das.endpoint` on filesystem
contracts. Two new rules:

- `das.spec_ref` is **required** for every contract on a filesystem source.
  Missing → validation issue with fix hint:
  *"filesystem contracts must declare `das.spec_ref` with at least
  `format` and `path`."*
- `das.spec_ref.format` ∈ `{"csv", "excel", "xml"}`. Required-key
  enforcement per format:
  - `csv`: requires `path`. Optional: `delimiter` (default `","`),
    `encoding` (default `"utf-8"`), `header` (default `true`).
  - `excel`: requires `path`, `sheet`. Optional: `header_row` (default `0`).
  - `xml`: requires `path`, `record_xpath`.
- Unknown keys under `das.spec_ref` produce a **warning**, not an error.
  Forward-compat: future dialects can add keys without a contract revision.

### `das.spec_ref` shape per format

The contract carries the file-selection + parse config. One `_source.yml`
hosts many ODCS contracts, each pointing at its own glob with its own
format. Bootstrap emits one contract per (format, sub-pattern) cluster.

#### CSV

```yaml
das:
  spec_ref:
    format: csv
    path: "transactions/*.csv"        # glob, relative to source endpoint
    delimiter: ","                    # optional
    encoding: "utf-8"                 # optional
    header: true                      # optional
```

#### Excel

```yaml
das:
  spec_ref:
    format: excel
    path: "budgets/*.xlsx"
    sheet: "Sheet1"                   # required: sheet name or 0-indexed int
    header_row: 0                     # optional
```

#### XML

```yaml
das:
  spec_ref:
    format: xml
    path: "feeds/*.xml"
    record_xpath: "./record"          # required: XPath to repeating record
```

### `das source add --type filesystem` ergonomics

```bash
das source add finance \
  --type filesystem \
  --url "./data/finance"
```

Rejection rules added to `cli.py:source_add`:

- `--auth` ≠ `none` with `--type filesystem` exits non-zero with:
  *"--auth is not used for filesystem sources."*
- `--url` containing `://` exits non-zero with:
  *"filesystem sources support local paths only in v0.x; remote URIs land
  with #41."* The check is a substring test, symmetric with the SQL
  validator at `cli.py:307`.

No `.env` block is written. The existing
`(auth != "none" or type_ == "sql")` env-prefix check at `cli.py:354`
stays unchanged — filesystem hits neither branch, so `.env` is left alone.

Why path-only, not `--root`/`--bucket` flags: same trap ADR-0006/ADR-0016
rejected. One `--url` is what users paste from a runbook. Glob patterns
live on contracts, where they belong.

### Bootstrap — walk endpoint, cluster, infer

`das contract bootstrap <source>` adds a fourth dispatch branch in
`cli.py`'s bootstrap path:

```python
elif scfg.spec.kind == "filesystem":
    from das_cli.bootstrap.filesystem import bootstrap_filesystem_contracts
    loaded = bootstrap_filesystem_contracts(scfg, source_name=source)
```

`bootstrap_filesystem_contracts(scfg, source_name) -> list[LoadedContract]`
(new module `src/das_cli/bootstrap/filesystem.py`):

#### Walk strategy

1. Resolve `endpoint` → absolute path via `Path(endpoint).expanduser().resolve()`.
   Reject `://` URIs at this layer too (defense in depth).
2. `Path(endpoint).rglob("*")`, filter to files, group by **(format,
   parent-relative-dir)**:
   - extension → format: `.csv` → csv; `.xlsx` / `.xlsm` → excel;
     `.xml` → xml. Other extensions → skipped with a warning emitted via
     `output.warn`.
   - "parent-relative-dir" = the file's parent directory relative to
     `endpoint`, so `transactions/2024/jan.csv` and `transactions/2024/feb.csv`
     cluster together while `budgets/2024.xlsx` stays its own cluster.
3. For each cluster, emit one ODCS contract whose `das.spec_ref.path` is
   `<parent-rel-dir>/*.<ext>`. Cluster name = leaf directory slug
   (reuses `bootstrap/naming.py:snake_case`). Excel files split further
   by sheet — one contract per (file-cluster, sheet) — because schemas
   differ per sheet.

#### Sample-based schema inference

Per cluster, read **one sample file** (first file in cluster sorted by name)
to infer columns + types.

- **CSV** — read first 1000 rows via `csv.DictReader`. Per-column type
  ladder, in order:
  1. all parse as int → `bigint`
  2. all parse as float → `double`
  3. all match ISO-8601 date → `date`
  4. all match ISO-8601 datetime → `timestamp`
  5. all in `{"true", "false", "0", "1"}` (case-insensitive, after
     numeric ruled out) → `boolean`
  6. else → `string`
  Any empty string in the sample → `nullable: true`.
- **Excel** — read first 1000 rows from the configured sheet via
  `openpyxl` read-only. Excel cells are pre-typed (`datetime`, `int`,
  `float`, `bool`, `str`); map cell type → ODCS type directly, no
  string-coercion guessing. `None` cells → `nullable: true`.
- **XML** — parse first 1000 records via `iterparse`. All leaf-text fields
  default to `string`. Any field absent in some records → `nullable: true`.
  XML has no native typing; users override types by hand-editing the
  contract if needed.

The 1000-row cap is a module-level constant (`_BOOTSTRAP_SAMPLE_ROWS`),
not user-tunable. Keeps bootstrap fast on huge files; users edit the
contract for misses.

#### Output

For each cluster, write `<source_dir>/<cluster_slug>.yml` containing the
standard ODCS skeleton:

- `schema[0].name` = cluster slug
- `schema[0].properties` = inferred columns (one `OdcsProperty` per column)
- `customProperties` carry `das.spec_ref` per format (Section "spec_ref shape")
- `das.endpoint` left **unset** — the source's `endpoint` is the root,
  per ADR-0014's per-resource override convention applied in reverse
  (filesystem contracts always inherit; overriding is a future feature)

Bootstrap is idempotent — re-running overwrites contract files but leaves
`_source.yml` alone, matching SQL/REST today.

**Auth note for #41:** when blob URLs land, fsspec credential pickup is
env-driven (`AWS_ACCESS_KEY_ID`, `AZURE_STORAGE_ACCOUNT`, etc.). Bootstrap's
walk strategy doesn't change — `Path(endpoint).rglob` becomes
`fsspec.open_files(endpoint)` enumeration. No public-API revision needed.

### Source factory dispatch

`dlt_glue/source_factory.py:build_extract_resources` adds a filesystem branch
analogous to the SQL one at line 187:

```python
def build_extract_resources(scfg, contracts, *, source_name, limit=None, progress_handle=None):
    if scfg.type in _HTTP_SOURCE_TYPES:
        return _build_http_resources(...)
    if scfg.type == "sql":
        return _build_sql_resources(...)
    if scfg.type == "filesystem":
        return _build_filesystem_resources(...)
    raise UnknownSourceTypeError(...)
```

`_build_filesystem_resources` dispatches per contract on
`das.spec_ref.format`, returning one `dlt.resource`-decorated generator
per contract. Each generator yields `{"_data": <row dict>}` blobs —
identical P1 discipline to `_make_http_resource` and `_make_sql_resource`
(ADR-0003). Format-specific reader functions live in a new module
`src/das_cli/dlt_glue/filesystem_readers.py` to keep `source_factory.py`
short.

#### CSV reader — `dlt.sources.filesystem`

dlt ships a first-party fsspec-backed source with CSV support. Chain:

```python
from dlt.sources.filesystem import filesystem, read_csv

stream = (
    filesystem(bucket_url=str(endpoint_path), file_glob=spec_ref["path"])
    | read_csv(
        delimiter=spec_ref.get("delimiter", ","),
        encoding=spec_ref.get("encoding", "utf-8"),
        header="infer" if spec_ref.get("header", True) else None,
    )
)
```

We get streaming, gzip handling, and partial-failure semantics for free.
Add `dlt[filesystem]` extra to `pyproject.toml` if not already pulled
transitively.

#### Excel reader — `openpyxl` read-only mode

No dlt-native Excel source exists. Custom generator:

```python
import fsspec
from openpyxl import load_workbook

for f in fsspec.open_files(f"{endpoint_path}/{spec_ref['path']}"):
    with f as fh:
        wb = load_workbook(fh, read_only=True, data_only=True)
        ws = wb[spec_ref["sheet"]] if isinstance(spec_ref["sheet"], str) else wb.worksheets[spec_ref["sheet"]]
        rows = ws.iter_rows(values_only=True)
        # consume header_row rows, then read header
        for _ in range(spec_ref.get("header_row", 0)):
            next(rows)
        header = list(next(rows))
        for row in rows:
            yield dict(zip(header, row))
```

`read_only=True` keeps memory bounded — openpyxl does not materialize the
whole sheet. `data_only=True` returns formula results, not formulae. Add
`openpyxl` to `pyproject.toml` deps.

#### XML reader — `lxml.etree.iterparse`

Custom generator:

```python
import fsspec
from lxml import etree

# Last segment of record_xpath is the matching tag.
tag = spec_ref["record_xpath"].rsplit("/", 1)[-1]

for f in fsspec.open_files(f"{endpoint_path}/{spec_ref['path']}"):
    with f as fh:
        for _, elem in etree.iterparse(fh, events=("end",), tag=tag):
            row = {child.tag: child.text for child in elem}
            for k, v in elem.attrib.items():
                row[f"@{k}"] = v
            # nested children with their own children → JSON-string fallback
            for child in elem:
                if len(child) > 0:
                    row[child.tag] = etree.tostring(child, encoding="unicode")
            yield row
            elem.clear()
```

Streaming + `elem.clear()` keeps memory bounded on multi-GB XML. The
`@`-prefix attribute convention matches dlt's existing JSON normalizer
idiom. Nested-children fallback to a serialized JSON-ish string —
documented in the ADR as the lossy edge. Add `lxml` to `pyproject.toml`.

#### Endpoint resolution

The factory resolves `endpoint` to an absolute path before passing to
readers: `endpoint_path = Path(scfg.endpoint).expanduser().resolve()`. The
validator already rejects `://` URIs upstream, so this path is local.

#### Per-contract resource shape

```python
@dlt.resource(
    name=contract.resource_name,
    write_disposition="append",
    columns={"_data": {"data_type": "json", "nullable": False}},
    primary_key=None,
)
def _gen(spec_ref=spec_ref, endpoint_path=endpoint_path):
    rows = _dispatch_reader(spec_ref, endpoint_path)
    stream = ({"_data": row} for row in rows)
    if limit is not None:
        stream = _limit_gen(stream, limit)
    if progress_handle is not None:
        stream = progress_handle.wrap(contract.resource_name, stream)
    yield from stream
```

Same `_data: json` blob discipline as HTTP/SQL. PK enforcement remains in
P2 (ADR-0003).

#### Cursor / incremental

Filesystem sources have **no incremental cursor in v0.x**. A natural
fit — file mtime, or a "loaded files" list — exists, but it requires
state shape that doesn't map cleanly onto `dlt.sources.incremental`. Defer.
`das extract --full` is the only mode for filesystem sources; the contract
freeze (ADR-0012) and append-row-hash dedupe (ADR-0004) handle re-runs.

### Doctor

`src/das_cli/doctor.py` adds a one-line note when `scfg.type == "filesystem"`:

- `endpoint` resolves to an existing directory on disk (`Path(endpoint).is_dir()`).
- The directory is non-empty (warn-only if empty — useful for fresh setups).

Mirrors the SQL `doctor` config-typo hygiene check. No file-content reads.

## Test strategy

Three layers, mirroring the SQL design's structure.

### Unit — pure-Python, no I/O beyond `tmp_path`

- `tests/unit/test_source_factory_filesystem.py`
  - `build_extract_resources` returns filesystem resources for
    `type: filesystem`, raises `UnknownSourceTypeError` when the type
    is unknown.
  - `_build_filesystem_resources` dispatches per contract on
    `das.spec_ref.format`.
  - `format: parquet` (unsupported) raises a clear message.
- `tests/unit/test_filesystem_readers.py`
  - CSV reader: fixture dir with two files, glob filters one out, all
    rows yielded as dicts.
  - Excel reader: fixture xlsx with two sheets; named-sheet selection,
    int-index selection, `header_row > 0` skipping.
  - XML reader: fixture with attributes, leaf children, nested children;
    assert flat dict, `@`-prefixed attributes, JSON-string fallback for
    nested.
  - XML reader: 10k-element synthetic file, assert
    `len(elem) == 0` (cleared) after each yield.
- `tests/unit/test_bootstrap_filesystem.py`
  - Cluster by (format, parent-rel-dir): mixed dir tree → expected
    contract count.
  - One Excel file, two sheets → two contracts.
  - CSV type-inference ladder: int / float / date / datetime / bool /
    string columns each correctly typed; `nullable: true` set when sample
    contains an empty string.
  - Excel type mapping: `datetime`, `int`, `float`, `bool`, `str` cells
    each map to expected ODCS types.
  - XML: all leaf fields → `string`; absent fields → `nullable: true`.
  - Skips unknown extensions with a warning; idempotent on re-run.
- `tests/unit/test_source_yml_model.py` (extend)
  - `spec.kind: filesystem` rejects `metadata_url` / `swagger_url` /
    `schemas` / `tables` / `include_views`.
- `tests/unit/test_validator.py` (extend, or add `test_validator_filesystem.py`)
  - Filesystem contract without `das.spec_ref` → validation issue.
  - One parametrized test per format covering each required key.
  - Unknown `spec_ref` key → warning, not error.
  - `das.endpoint` on a filesystem contract → still rejected
    (existing line 172 behavior; one explicit case for `s3://`).
- `tests/unit/test_cli_source_add.py` (extend)
  - `source add --type filesystem --url s3://bucket` → non-zero with
    the v0.x message.
  - `source add --type filesystem --url ./data --auth basic` →
    non-zero with the auth-rejection message.
  - `source add --type filesystem --url ./data` → writes
    `_source.yml` with `type: filesystem`, no `.env` block touched.

### Integration — real files via fixtures, no Docker

- `tests/integration/test_extract_pipeline_filesystem.py`
  - Fixture dirs under `tests/fixtures/filesystem/{csv,excel,xml}/` with
    small (kilobyte) sample files. Hand-written `_source.yml` and ODCS
    contracts (or run `bootstrap`).
  - Invoke `das extract`. Assert: JSONL files appear under `landing/`,
    each row has `_data` populated, `_extracted_on` partition is set.
  - Run twice with the same input — assert idempotent re-load behavior
    via P2 row-hash dedupe (ADR-0004).
- `tests/integration/test_bootstrap_filesystem.py`
  - Walk a fixture tree with mixed CSVs/XMLs in two sub-dirs plus an
    Excel file with two sheets. Assert emitted ODCS YAML matches
    golden files under `tests/fixtures/filesystem/golden/`.

### E2E — testcontainers not needed

Filesystem sources have no external dependency. The e2e tier reuses the
existing CLI happy-path harness:

- `tests/e2e/test_filesystem.py`
  - `init` → `source add --type filesystem` → `contract bootstrap` →
    `extract` → `load` against a deterministic fixture tree containing
    one cluster per format. Assert row counts in the destination,
    schema match, and second-extract idempotence.

When #41 lands, an e2e job for blob-backed filesystem sources can be added
without revisiting this design — the reader code stays unchanged.

## Implementation sequence

Each step is a separately-green commit.

1. **Models + spec validation.** Extend `SpecKind` to accept
   `"filesystem"`; broaden `_enforce_kind_field_compatibility`. Validator:
   require `das.spec_ref`; per-format key enforcement; unknown-key
   warning. Unit tests for model + validator.
2. **CLI ergonomics.** `source add --type filesystem`: reject `://` URLs,
   reject non-`none` `--auth`, write `_source.yml`, skip `.env` block.
   Unit tests.
3. **Readers module.** New `dlt_glue/filesystem_readers.py` with
   `read_csv_files`, `read_excel_files`, `read_xml_files`. Unit tests
   covering glob filtering, sheet selection, XML attribute / nested-child
   handling, memory hygiene.
4. **Source factory dispatch.** `_build_filesystem_resources` in
   `dlt_glue/source_factory.py`. SQLite-style integration test for full
   CSV → JSONL round-trip via `das extract`.
5. **Bootstrap module.** `bootstrap/filesystem.py` driving the
   walk + cluster + sample-infer flow. Integration test against a
   fixture tree with golden ODCS YAML.
6. **Doctor note.** Filesystem endpoint dir-existence check.
7. **Pyproject deps.** Add `openpyxl`, `lxml`. Confirm
   `dlt[filesystem]` extra (and pull if missing).
8. **E2E.** `tests/e2e/test_filesystem.py` covering all three formats
   end-to-end.
9. **ADR + README + index.** ADR-0019, ADR index row, README "Verified"
   matrix + quickstart example, inline `# See ADR-0019` comments.

## Risk surface

- **fsspec local-path vs blob-URI semantics.** v0.x rejects `://`, so
  fsspec is fed concrete paths. When #41 wires blobs, fsspec's
  glob-with-protocol layer takes over; tested-against-locals readers
  should transfer cleanly because they call `fsspec.open_files`, not
  `Path.glob`. Mitigation: e2e-blob test added with #41.
- **CSV type inference miscalls.** A sample column of `"01"`, `"02"`,
  `"03"` reads as int — fine for line numbers, wrong for ZIP codes.
  Mitigation: documented as "edit the contract". The 1000-row cap means
  inference is fast enough to re-run.
- **Excel sheet identity drift.** A user renames a sheet, the contract's
  `spec_ref.sheet: "Sheet1"` now misses. Mitigation: the reader raises
  a clear `KeyError`-derived message naming both the file and the
  configured sheet. Doctor check could grow a "all configured sheets
  exist" probe later; out of scope here.
- **XML nested-content lossiness.** Children-with-children flatten to a
  JSON-ish string. Users with deeply-nested XML get a single column
  worth of escaped markup. Documented as a follow-up if users hit it
  (`das.spec_ref.flatten_depth: N` would be the natural extension).
- **lxml C extension on minimal CI images.** Wheels exist for all
  manylinux + macOS + Windows variants; pure-Python fallback is not
  needed. Slight install-time cost on cold CI caches.
- **Glob ambiguity at very large file counts.** A 100k-file glob will
  block bootstrap for a moment. Mitigation: bootstrap reads only one
  sample file per cluster — discovery walks all paths but doesn't open
  them.
- **dlt `read_csv` import path stability.** `dlt.sources.filesystem.read_csv`
  is the documented entry point on dlt 1.26. Implementation step verifies
  the exact import; same risk-handling pattern as ADR-0018 used for
  `sql_table`.

## ADR

One new ADR: **`docs/adrs/0019-filesystem-source-via-fsspec.md`**.

- **Decision A:** filesystem source dispatch lives as a small
  `_build_filesystem_resources` branch in `dlt_glue/source_factory.py`,
  alongside HTTP and SQL. Per-format dispatch happens inside, calling
  three readers in `dlt_glue/filesystem_readers.py`. No registry. Adding
  a future format is a reader function + a `SpecKind` extension + an
  e2e test.
- **Decision B:** per-resource `das.spec_ref` carries `format` plus
  format-specific keys. The source declares only the root path. One
  source can host mixed formats and globs.
- **Decision C:** CSV uses `dlt.sources.filesystem` (first-party,
  fsspec-native, streaming). Excel uses `openpyxl` in `read_only=True,
  data_only=True` mode. XML uses `lxml.etree.iterparse` with shallow
  flattening; nested children fall back to a JSON-string column.
- **Decision D:** v0.x supports local paths only; remote URIs reserved
  for #41. The reader code is fsspec-ready; only the validator and the
  CLI gate the protocol.
- **Decision E:** bootstrap walks the endpoint, clusters files by
  (format, parent-relative-dir), splits Excel by sheet, infers types
  from a 1000-row sample. No incremental cursor in v0.x — `--full` is
  the only extract mode for filesystem sources.
- **Alternatives considered:**
  - One contract per file — rejected: explodes contract count, breaks
    the "schema per logical table" mental model.
  - Format inference at runtime (no `format` key on `spec_ref`) —
    rejected: makes contracts non-self-describing and hides behavior.
  - Use dlt REST source for XML — rejected: assumes HTTP, not fsspec.
  - Pandas for Excel and CSV — rejected: heavyweight, eager-loads,
    gives nothing dlt's filesystem source + openpyxl streaming don't.
  - Generic "tabular file" type with format as enum on the source —
    rejected: kills per-resource format flexibility for mixed-format
    source dirs.
  - Registry-style format dispatch — rejected, same reasoning as
    ADR-0016 / ADR-0018.
- **Consequences:** das-cli now imports `openpyxl` and `lxml` at runtime
  (always-available extras, not user-conditional). XML nested-content
  flattening is lossy; flagged for future revisit. Type inference is
  sample-based and can mis-call edge columns; users edit the contract
  to fix. Locks in fsspec as the file-access layer, which is what #41
  also wants — the destination half of #41 reuses the same idiom.

## Documentation updates

- `README.md` "Verified" matrix — add `CSV (filesystem)`,
  `Excel (filesystem)`, `XML (filesystem)` rows against `DuckDB`.
  DuckLake-as-target for filesystem sources is filed as a follow-up.
- `README.md` Quickstart — append a small `--type filesystem` example
  block under the existing SQL example.
- `docs/adrs/README.md` — append the ADR-0019 row.
- Inline `# See ADR-0019` comments on `_build_filesystem_resources`,
  the three reader functions, and `bootstrap_filesystem_contracts`,
  per the CLAUDE.md pointer-to-ADR convention.

## Done criteria

- All existing tests green (unit, integration, e2e).
- New tests green: unit `test_source_factory_filesystem.py`,
  `test_filesystem_readers.py`, `test_bootstrap_filesystem.py`;
  extended `test_source_yml_model.py`, `test_validator.py`,
  `test_cli_source_add.py`; integration
  `test_extract_pipeline_filesystem.py`, `test_bootstrap_filesystem.py`;
  e2e `test_filesystem.py`.
- README "Verified" matrix lists CSV, Excel, XML against DuckDB.
- `docs/adrs/0019-filesystem-source-via-fsspec.md` committed; ADR
  index row added.
- Pre-commit (ruff, mypy strict) clean.
- Backwards compatibility verified: existing OData / OpenAPI / SQL
  workspaces, contracts, and `_source.yml` files unchanged.
- Issue #49 closes; sub-issues #37, #38, #39 close together.
