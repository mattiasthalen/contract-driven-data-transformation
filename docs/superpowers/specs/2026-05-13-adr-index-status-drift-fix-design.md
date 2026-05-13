# ADR README Status drift fix + tightened pre-merge check

- **Date:** 2026-05-13
- **Scope:** doc-only (`docs/adrs/README.md`, `CLAUDE.md`)
- **Status:** Approved by user (brainstorm 2026-05-13)

## Problem

A read-through of `docs/adrs/README.md` against the ADR files surfaced three
rows whose Status column had drifted from the file's `- **Status:**` line:

| # | README said | File said |
|---|---|---|
| 0006 | `Accepted` | `Accepted (extended by ADR-0015)` |
| 0017 | `Accepted` | `Accepted (cloud-Delta consequence superseded for Azure by ADR-0020)` |
| 0021 | `Accepted` | `Supersedes ADR-0020` |

The existing pre-merge ADR check in `CLAUDE.md` (item 2) verifies title
equality between file and README but does *not* verify Status equality, so
the index can silently fall out of sync.

## Goal

1. Restore index/file Status equality for all 25 ADRs.
2. Extend the manual pre-merge check so the same drift cannot reach `main`
   undetected.

## Non-goals

- No automated CI step, pre-commit hook, or checked-in verification script.
  The check stays manual via inline grep recipes in CLAUDE.md.
- No edits to ADR file bodies. Per CLAUDE.md lifecycle, merged ADRs allow
  only Status-field edits. The non-canonical `Accepted (extended by …)` /
  `Supersedes ADR-0020` strings remain on file — they are the only on-file
  pointer to the related ADR and stripping them would be a one-way
  information loss the lifecycle won't let us replace in the body.
- No lifecycle re-wording, no new ADR, no Related-column restructure of
  the README. (Considered and deferred — out of scope for this fix.)

## Constraints

- **Lifecycle (CLAUDE.md):** Once merged to main, an ADR's only allowed
  in-place edit is the Status field. ADRs 0006, 0017, 0021 are merged, so
  this fix touches their README rows, not their file bodies.
- **No new repo artifacts.** User-selected scope is "drift fix + manual
  check"; no script under `scripts/`.

## Design

### Change 1 — `docs/adrs/README.md`

Three Status cells updated to mirror the file's `- **Status:**` line verbatim:

| Row | New Status |
|---|---|
| 0006 | `Accepted (extended by ADR-0015)` |
| 0017 | `Accepted (cloud-Delta consequence superseded for Azure by ADR-0020)` |
| 0021 | `Supersedes ADR-0020` |

All other 22 rows already match — left untouched.

### Change 2 — `CLAUDE.md` pre-merge ADR check, item 2

Replace:

> 2. Run `head -1 docs/adrs/0*.md` and confirm every ADR file has a
>    matching row in `docs/adrs/README.md` whose title equals the file's
>    `# NNNN.` heading verbatim.

With:

> 2. Confirm every ADR file has a matching row in `docs/adrs/README.md`
>    whose title equals the file's `# NNNN.` heading verbatim AND whose
>    Status column equals the file's `- **Status:**` line verbatim. Quick
>    check: `head -1 docs/adrs/0*.md` for titles,
>    `grep '^- \*\*Status:\*\*' docs/adrs/0*.md` for statuses.

Items 1 and 3 untouched.

## Verification

A one-shot bash loop iterates every `docs/adrs/0*.md`, extracts each file's
title and Status, and compares against the matching README row. Expected
output: `OK: all 25 ADRs match titles+statuses in README`.

```bash
fail=0
for f in docs/adrs/0*.md; do
  n=$(basename "$f" | cut -c1-4)
  t=$(head -1 "$f" | sed 's/^# [0-9]*\. //')
  s=$(grep '^- \*\*Status:\*\*' "$f" | sed 's/^- \*\*Status:\*\* //')
  row=$(grep "^| $n |" docs/adrs/README.md)
  rt=$(printf '%s' "$row" | awk -F' \\| ' '{print $2}')
  rs=$(printf '%s' "$row" | awk -F' \\| ' '{print $3}' | sed 's/ |$//')
  if [ "$t" != "$rt" ] || [ "$s" != "$rs" ]; then
    fail=1
    echo "DRIFT $n: file=[$t|$s] readme=[$rt|$rs]"
  fi
done
[ "$fail" = "0" ] && echo "OK: all 25 ADRs match titles+statuses in README"
```

This loop is documentation of how the manual check works; it does not get
committed as a script. The inline `head -1` + `grep` recipes in CLAUDE.md
are what future contributors run.

## Risk and reversibility

Reversibility: trivial — both files are doc, no production behavior. A
revert of two files restores prior state.

Failure modes:

- The README format could change (e.g., a Related column added). The
  inline grep recipe and the verification loop both assume the current
  three-column layout. If the README is restructured, item 2 of the
  pre-merge check needs to be re-tightened. This is acceptable — any such
  restructure is a deliberate change that should pass through ADR review.

## Out-of-scope follow-ups (not part of this work)

- Sharpen CLAUDE.md lifecycle wording — the current "Decision and Context
  sections are immutable" vs "the only in-place edit allowed is the Status
  field" pair has mild internal tension. Worth a separate pass.
- Add `scripts/check_adr_index.sh` as a one-command manual helper. Worth
  it if the inline grep ever proves error-prone in practice.
- Consider a `Related` column in the README so future "extended by" /
  "supersedes" relationships have a structured home that doesn't require
  smuggling them into the Status field.
