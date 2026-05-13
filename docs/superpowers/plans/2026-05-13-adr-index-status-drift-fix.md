# ADR README Status drift fix + tightened pre-merge check — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore Status-column equality between `docs/adrs/README.md` and the 25 ADR files, and tighten the manual pre-merge check in `CLAUDE.md` so the same drift cannot reach `main` undetected.

**Architecture:** Doc-only change in two files. No new repo artifacts, no edits to ADR file bodies (lifecycle forbids), no CI/precommit automation. A bash verification loop demonstrates correctness before and after each change; the loop is not checked in.

**Tech Stack:** Markdown, bash. No application code touched.

**Spec:** `docs/superpowers/specs/2026-05-13-adr-index-status-drift-fix-design.md`

---

## File Structure

- **Modify:** `docs/adrs/README.md` — Status cells for rows 0006, 0017, 0021. All other 22 rows untouched.
- **Modify:** `CLAUDE.md` — "Pre-merge ADR check", item 2 only. Items 1 and 3 untouched.

Both files have a single, narrow responsibility for this work. No file splits or refactors.

---

### Task 1: Establish the verification check and confirm initial drift

**Files:**
- Read: `docs/adrs/README.md`, `docs/adrs/0*.md`

This is the plan's "failing test". The same bash loop is the regression check used after every edit.

- [ ] **Step 1: Run the drift check, expect three drifts**

Run from the repo root:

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

Expected output on a fresh branch off `main`:

```
DRIFT 0006: file=[...|Accepted (extended by ADR-0015)] readme=[...|Accepted]
DRIFT 0017: file=[...|Accepted (cloud-Delta consequence superseded for Azure by ADR-0020)] readme=[...|Accepted]
DRIFT 0021: file=[...|Supersedes ADR-0020] readme=[...|Accepted]
```

If the loop prints `OK: all 25 ADRs match titles+statuses in README` here, the worktree already has Task 2 applied — skip to Task 3.

---

### Task 2: Mirror file Status into the three drifted README rows

**Files:**
- Modify: `docs/adrs/README.md` (rows 0006, 0017, 0021)

- [ ] **Step 1: Update the 0006 row**

In `docs/adrs/README.md`, replace this line:

```
| 0006 | Bootstrap mix: custom OData parser, direct OpenAPI walker | Accepted |
```

with:

```
| 0006 | Bootstrap mix: custom OData parser, direct OpenAPI walker | Accepted (extended by ADR-0015) |
```

- [ ] **Step 2: Update the 0017 row**

In `docs/adrs/README.md`, replace this line:

```
| 0017 | Delta destination via filesystem alias | Accepted |
```

with:

```
| 0017 | Delta destination via filesystem alias | Accepted (cloud-Delta consequence superseded for Azure by ADR-0020) |
```

- [ ] **Step 3: Update the 0021 row**

In `docs/adrs/README.md`, replace this line:

```
| 0021 | OneLake DuckDB read-back via PROVIDER ACCESS_TOKEN secret | Accepted |
```

with:

```
| 0021 | OneLake DuckDB read-back via PROVIDER ACCESS_TOKEN secret | Supersedes ADR-0020 |
```

- [ ] **Step 4: Re-run the drift check, expect OK**

Re-run the bash loop from Task 1, Step 1. Expected output:

```
OK: all 25 ADRs match titles+statuses in README
```

If any `DRIFT` lines remain, the row content typed in Steps 1–3 doesn't match the file's `- **Status:**` line exactly — re-read the file and copy verbatim (including spacing and punctuation).

---

### Task 3: Tighten CLAUDE.md pre-merge check item 2

**Files:**
- Modify: `CLAUDE.md` (Pre-merge ADR check section, item 2)

- [ ] **Step 1: Replace item 2**

In `CLAUDE.md`, locate the "Pre-merge ADR check" section and replace this block:

```
2. Run `head -1 docs/adrs/0*.md` and confirm every ADR file has a matching
   row in `docs/adrs/README.md` whose title equals the file's `# NNNN.`
   heading verbatim.
```

with:

```
2. Confirm every ADR file has a matching row in `docs/adrs/README.md`
   whose title equals the file's `# NNNN.` heading verbatim AND whose
   Status column equals the file's `- **Status:**` line verbatim. Quick
   check: `head -1 docs/adrs/0*.md` for titles,
   `grep '^- \*\*Status:\*\*' docs/adrs/0*.md` for statuses.
```

Items 1 and 3 of the Pre-merge ADR check are untouched.

- [ ] **Step 2: Verify the new wording is in place**

Run:

```bash
grep -A 5 "^2\. Confirm every ADR file" CLAUDE.md
```

Expected: prints the new item 2 block, including the line containing `Status column equals the file's` and the line containing `grep '^- \*\*Status:\*\*'`.

- [ ] **Step 3: Verify the old wording is gone**

Run:

```bash
grep -c "Run \`head -1 docs/adrs/0\*.md\` and confirm every ADR file" CLAUDE.md
```

Expected: `0`.

---

### Task 4: Final regression check and commit

**Files:**
- Stage: `docs/adrs/README.md`, `CLAUDE.md`

- [ ] **Step 1: Re-run the drift check one last time**

Re-run the bash loop from Task 1, Step 1. Expected output:

```
OK: all 25 ADRs match titles+statuses in README
```

- [ ] **Step 2: Inspect the diff**

Run:

```bash
git diff --stat docs/adrs/README.md CLAUDE.md
git diff docs/adrs/README.md CLAUDE.md
```

Expected: exactly three changed lines in `docs/adrs/README.md` (rows 0006, 0017, 0021) and the item 2 block in `CLAUDE.md` (5 lines replaced with 5 lines).

- [ ] **Step 3: Commit**

```bash
git add docs/adrs/README.md CLAUDE.md
git commit -m "$(cat <<'EOF'
docs(adr): mirror file Status in README index + tighten pre-merge check

Restores Status-column equality for ADRs 0006, 0017, 0021 — their files
already carried non-canonical Status annotations ("Accepted (extended by
…)" / "Supersedes ADR-0020") that the README had silently dropped.

Per CLAUDE.md lifecycle, merged ADRs allow only Status-field edits, so
the fix is README-side: the index mirrors each file's `- **Status:**`
line verbatim.

CLAUDE.md's pre-merge ADR check (item 2) now verifies both title AND
Status equality between file and README, with inline grep recipes, so
the same drift cannot reach main undetected.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
EOF
)"
```

- [ ] **Step 4: Confirm commit landed**

Run:

```bash
git log -1 --stat
```

Expected: latest commit shows `docs/adrs/README.md` and `CLAUDE.md` modified, three insertions + three deletions in README, six insertions + three deletions in CLAUDE.md (give or take whitespace).

---

## Self-Review

**Spec coverage:**
- Problem (drift on 0006/0017/0021) → addressed in Task 2.
- Goal #1 (restore equality) → Task 2.
- Goal #2 (extend pre-merge check) → Task 3.
- Non-goals (no script, no body edits, no lifecycle re-wording, no Related column) → respected; no task touches those.
- Verification (the 25-ADR loop) → used in Task 1 and re-run in Tasks 2 and 4.

**Placeholder scan:** No "TBD", "TODO", "appropriate error handling", or "similar to Task N". Each step shows the exact content to write or the exact command to run, with expected output.

**Type consistency:** N/A (no code).

**Idempotency note:** If the worktree already contains the changes (as is the case for the current `worktree-adr-status-canonicalize` branch), Task 1's check passes immediately and Task 2 is a no-op. Task 4 still applies — the commit step lands the work. The plan is safe to run from either a fresh branch or the current worktree.
