# ADR Index Sync — Design

- **Date:** 2026-05-07
- **Issue:** [#21](https://github.com/mattiasthalen/das-cli/issues/21) — `docs(adrs): index out of sync after 0013→0014, 0014→0015 renumber`
- **Author:** mattiasthalen

## Context

Commit `32ae9d0` (`docs(adrs): renumber source-flexibility ADRs 0013→0014,
0014→0015`) renumbered two ADRs on the `v0.2-source-flexibility` branch before
merging to `main`, but the index in `docs/adrs/README.md` was not fully updated
to match. The current state:

- The last row of the index is labeled `0015` with the title "Load-date
  semantics", but the file on disk is `0013-load-date-semantics.md` and its
  front-matter heading is `# 0013.`. The row number is wrong.
- ADR-0014 (`0014-per-resource-das-endpoint.md` — "Per-resource `das.endpoint`
  for HTTP source resolution") is missing from the index.
- ADR-0015 (`0015-extend-openapi-bootstrap-to-walk-paths.md` — "Extend OpenAPI
  bootstrap to walk paths") is missing from the index.

A repository-wide audit of `ADR-001[3-5]` references was performed prior to
writing this spec. Findings:

- All `# See ADR-NNNN` citations in `src/` and `tests/` point at the correct
  current ADR (load-date for 0013; `das.endpoint` for 0014; OpenAPI walker
  for 0015).
- Top-level `README.md` ADR citations are correct.
- `docs/adrs/0006-bootstrap-mix-odata-openapi.md` carries the correct
  `(extended by ADR-0015)` annotation.
- Historical specs and plans under `docs/superpowers/` already use the
  post-renumber ADR numbers (they were authored on or after the renumber
  and document the work as performed). They are intentionally left as-is.

The only out-of-sync artifact is the index table in `docs/adrs/README.md`.

## Decision

Replace the broken last row of the `docs/adrs/README.md` index table with the
three rows that correctly reflect the on-disk state, in numerical order. No
other files change.

### Change

In `docs/adrs/README.md`, replace:

```
| 0015 | Load-date semantics: hive partition + derived staging columns | Accepted |
```

with:

```
| 0013 | Load-date semantics: hive partition + derived staging columns | Accepted |
| 0014 | Per-resource `das.endpoint` for HTTP source resolution        | Accepted |
| 0015 | Extend OpenAPI bootstrap to walk paths                        | Accepted |
```

Titles are taken verbatim from each ADR file's `# NNNN. <title>` heading.

### Verification

Before committing, run:

```sh
head -1 docs/adrs/0*.md
```

and visually confirm each `# NNNN. <title>` line matches the corresponding row
in the updated index (numbers 0001–0015). This is a one-shot sanity sweep, not
a recurring check.

## Alternatives considered

- **Verbatim fix only, no cross-check.** Edit just the three rows without the
  `head -1` sweep. Rejected because the sweep is ~30 seconds and gives full
  certainty that no other index title has drifted from its file's heading.
- **Auto-generate the index from filesystem.** Replace the hand-maintained
  table with a script that scans `docs/adrs/0*.md` and emits the table from
  each file's `# NNNN.` heading and `**Status:**` line. Rejected as premature:
  the index changes a handful of times per release at most, and the renumber
  that triggered this issue is itself a forbidden operation post-merge per
  the project's ADR lifecycle policy. The cost of tooling outweighs the
  benefit.
- **Add a CONTRIBUTING note documenting the renumber-and-audit procedure.**
  Rejected as YAGNI: the lifecycle policy in `CLAUDE.md` already forbids
  renumbering merged ADRs, so the situation that produced this drift should
  not recur.

## Consequences

- **Positive.** Index reflects on-disk reality. Anyone navigating the ADR
  directory by reading `README.md` first sees an accurate map.
- **Negative.** None of substance — the change is documentation only.
- **Neutral.** No code paths change. No tests added. No new tooling.

## Out of scope

- Code/comment ADR citations across `src/`, `tests/`, the top-level
  `README.md`, and `docs/superpowers/` — already audited clean.
- The `(extended by ADR-0015)` annotation on `docs/adrs/0006-…md` — already
  correct.
- Any future automation to keep the index in sync with the filesystem.
