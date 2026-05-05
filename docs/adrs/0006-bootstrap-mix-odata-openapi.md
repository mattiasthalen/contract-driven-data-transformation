# 0006. Bootstrap mix: custom OData parser, `datacontract-cli` for OpenAPI

- **Status:** Accepted
- **Date:** 2026-05-05
- **Deciders:** mattiasthalen

## Context

`das contract bootstrap` must turn a source spec (OData `$metadata` XML or OpenAPI JSON) into ODCS YAML files. Implementations exist for some formats but not all.

## Decision

- **OData**: own the parser. Use `pyodata` to read `$metadata`; write our own ODCS emitter for the EDM-type → ODCS-logicalType mapping.
- **OpenAPI**: delegate to `datacontract-cli import --format openapi`. Post-process its output to add our `customProperties` (das.cursor, das.spec_ref, snake_case names).
- **Sample-from-lake**: own the inference. Walk recent JSONL records, infer types, emit `status: draft` ODCS.

## Alternatives considered

- **Hand-roll both parsers.** Reinvents wheels; OpenAPI edge cases are vast.
- **Delegate both.** `datacontract-cli` doesn't currently support OData import.

## Consequences

- We maintain ~one file of OData mapping logic (`bootstrap/odata.py`).
- OpenAPI bootstrap follows `datacontract-cli`'s evolution — pinned in `pyproject.toml`.
- Sample-fallback works for any source after a first successful extract.
- Future formats (Avro, Protobuf) reuse the delegate-then-postprocess pattern.
