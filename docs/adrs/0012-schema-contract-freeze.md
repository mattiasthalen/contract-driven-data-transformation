# 0012. Schema enforcement = `schema_contract: freeze` (tables/columns/data_type)

- **Status:** Accepted
- **Date:** 2026-05-05
- **Deciders:** mattiasthalen

## Context

dlt's `schema_contract` parameter offers `evolve` (allow drift), `freeze` (reject drift), or per-section `discard_value` / `discard_row`. P2's purpose is contract enforcement; drift must surface loudly.

## Decision

P2 resources use `schema_contract={"tables": "freeze", "columns": "freeze", "data_type": "freeze"}` everywhere. Drift fails the load with exit code 5.

## Alternatives considered

- **`evolve`.** Auto-adds new columns; defeats the contract's purpose.
- **`discard_value` / `discard_row`.** Silently drops drifted data; data loss without alarms.
- **Per-resource opt-out.** Premature; if a resource truly can't conform, that's a contract bug.

## Consequences

- A new column in source data fails the load. The fix is to update the contract via `das contract diff` + edit + commit, then re-run.
- Type changes fail the load. Same fix path.
- `das contract diff` becomes essential for understanding what drifted.
- Engineers can't sidestep the contract by piling on raw fields.
