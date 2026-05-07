# ADR Index Sync Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Repair the broken last row of the ADR index in `docs/adrs/README.md` so it reflects on-disk reality (issue #21).

**Architecture:** Single-file documentation edit. Replace the malformed `0015` row with three correctly-numbered rows (0013, 0014, 0015), titles taken verbatim from each ADR file's `# NNNN.` heading. Cross-check all index titles against file headings before committing.

**Tech Stack:** Markdown only. No code, no tests, no tooling.

**Spec:** `docs/superpowers/specs/2026-05-07-adr-index-sync-design.md`

---

## Task 1: Cross-check ADR titles against the existing index

Goal: confirm rows 0001–0012 in the current index match each ADR file's `# NNNN.` heading verbatim, so we know the only broken row is the last one. This is the verification step from the spec, run *before* the edit so we have a clean baseline.

**Files:**
- Read: `docs/adrs/README.md`
- Read: `docs/adrs/0*.md` (headings only)

- [ ] **Step 1: Dump every ADR file's first line**

Run:

```bash
head -n 1 docs/adrs/0*.md
```

Expected output (one block, with `==> filename <==` separators):

```
==> docs/adrs/0001-python-not-go.md <==
# 0001. Python over Go for the CLI

==> docs/adrs/0002-two-pipeline-architecture.md <==
# 0002. Two-pipeline architecture (extract vs. load)

==> docs/adrs/0003-p1-blob-pattern.md <==
# 0003. P1 uses dlt's pipeline with `_data: json` blob pattern

==> docs/adrs/0004-append-row-hash-change-detection.md <==
# 0004. Append + row-hash change detection over SCD2 merge

==> docs/adrs/0005-odcs-plus-source-yml-hybrid.md <==
# 0005. ODCS v3 for resource contracts; custom `_source.yml` for connection

==> docs/adrs/0006-bootstrap-mix-odata-openapi.md <==
# 0006. Bootstrap mix: custom OData parser, `datacontract-cli` for OpenAPI

==> docs/adrs/0007-secrets-via-env-var-jinja.md <==
# 0007. Secrets via Jinja `env_var(...)` only — no `.dlt/secrets.toml`

==> docs/adrs/0008-single-p2-per-source-p1.md <==
# 0008. One P2 pipeline; one P1 pipeline per source

==> docs/adrs/0009-dlt-config-via-python-objects.md <==
# 0009. dlt config flows via Python objects, not `.dlt/config.toml`

==> docs/adrs/0010-tests-in-cli-repo.md <==
# 0010. CLI tests live in the CLI repo; user workspaces get only `das doctor`/`das validate` wrappers

==> docs/adrs/0011-das-namespace-custom-properties.md <==
# 0011. `das.*` namespace for ODCS `customProperties`

==> docs/adrs/0012-schema-contract-freeze.md <==
# 0012. Schema enforcement via `data_type: freeze` plus contract projection

==> docs/adrs/0013-load-date-semantics.md <==
# 0013. Load-date semantics: hive partition + derived staging columns

==> docs/adrs/0014-per-resource-das-endpoint.md <==
# 0014. Per-resource `das.endpoint` for HTTP source resolution

==> docs/adrs/0015-extend-openapi-bootstrap-to-walk-paths.md <==
# 0015. Extend OpenAPI bootstrap to walk `paths`
```

- [ ] **Step 2: Compare each heading to its index row in `docs/adrs/README.md`**

For numbers 0001–0012, the title text after `# NNNN.` in the heading must equal the title text in column 2 of the index row (lines 10–21). If any mismatch is found beyond the known 0013/0014/0015 problem, **stop** and surface it to the user before continuing.

For 0013/0014/0015, expect mismatch (this is what we are fixing).

Expected: rows 0001–0012 are clean. Row 0015 in the index has the wrong number for "Load-date semantics". Rows for 0014 and 0015 are missing.

No commit for this task — verification only.

---

## Task 2: Replace the broken row with three correct rows

Goal: edit the index table so the last three rows reflect the on-disk ADR files in numerical order.

**Files:**
- Modify: `docs/adrs/README.md:22`

- [ ] **Step 1: Apply the edit**

Replace this single line at `docs/adrs/README.md:22`:

```
| 0015 | Load-date semantics: hive partition + derived staging columns | Accepted |
```

With these three lines in this exact order:

```
| 0013 | Load-date semantics: hive partition + derived staging columns | Accepted |
| 0014 | Per-resource `das.endpoint` for HTTP source resolution        | Accepted |
| 0015 | Extend OpenAPI bootstrap to walk paths                        | Accepted |
```

Notes on the new rows:
- `0013` title: copied verbatim from `docs/adrs/0013-load-date-semantics.md` line 1 (`# 0013. Load-date semantics: hive partition + derived staging columns`).
- `0014` title: copied verbatim from `docs/adrs/0014-per-resource-das-endpoint.md` line 1 (`# 0014. Per-resource \`das.endpoint\` for HTTP source resolution`). Backticks around `das.endpoint` are preserved.
- `0015` title: copied from `docs/adrs/0015-extend-openapi-bootstrap-to-walk-paths.md` line 1 (`# 0015. Extend OpenAPI bootstrap to walk \`paths\``). The index row drops the backticks around `paths` — the existing index style does not use code formatting in titles when the file heading does (compare row 0011 "`das.*` namespace…" which *does* keep backticks for `das.*`; we keep backticks for `das.endpoint` for the same reason but treat `paths` as plain English here since the issue's "Suggested fix" block writes it without backticks). Use the form `Extend OpenAPI bootstrap to walk paths` to match the issue's suggested fix verbatim.

After the edit, the bottom of the table should read:

```
| 0011 | `das.*` namespace for ODCS `customProperties` | Accepted |
| 0012 | Schema enforcement via `data_type: freeze` plus contract projection | Accepted |
| 0013 | Load-date semantics: hive partition + derived staging columns | Accepted |
| 0014 | Per-resource `das.endpoint` for HTTP source resolution        | Accepted |
| 0015 | Extend OpenAPI bootstrap to walk paths                        | Accepted |
```

- [ ] **Step 2: Verify the edit**

Run:

```bash
sed -n '6,30p' docs/adrs/README.md
```

Expected: the index begins at line 6 (`## Index`), the table header at lines 8–9, rows 0001–0015 in numerical order with no gaps and no duplicates. Total table row count = 15 data rows + 1 header + 1 separator.

Also run a sanity grep that no row references a number outside the on-disk range:

```bash
grep -E '^\| 00(1[6-9]|[2-9][0-9]) ' docs/adrs/README.md
```

Expected: no output.

- [ ] **Step 3: Commit**

```bash
git add docs/adrs/README.md
git commit -m "docs(adrs): sync index with on-disk ADRs after 0013-0015 renumber

Closes #21."
```

---

## Self-Review Notes

Spec coverage:
- Spec "Decision → Change" → Task 2 Step 1.
- Spec "Decision → Verification" (`head -1 docs/adrs/0*.md`) → Task 1 Step 1.
- Spec "Out of scope" → no tasks, as intended.

Placeholder scan: none.

Type consistency: N/A (no code).
