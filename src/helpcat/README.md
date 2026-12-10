# Python package

## Commander

| Module | Owns |
| --- | --- |
| `commander.py` | CLI arguments, request routing, planning, and final approval |
| `command_index.py` | Capture, discovery, parsing, and atomic snapshot writes |
| `catalog_cache.py` | Reading, listing, and removing saved help snapshots |
| `model_client.py` | JSON plan requests to the loopback model server |
| `planning_context.py` | User inputs, allowed choices, and the schema handed to the model |
| `invocations.py`, `usage_rules.py` | Supported command forms, option conflicts, and command validation |
| `docker_lifecycle.py` | Docker workflows that require explicit image and container state |
| `terminal_progress.py`, `terminal_review.py` | Progress, command presentation, and the read-only help inspector |

A request selects a saved catalog, picks documented command forms, and obtains
a plan from a built-in recipe or the model. Validation turns the plan into
arguments and help excerpts. The CLI renders those arguments for review and
uses an inline prompt before execution.

## HelpCat and research

`cli.py` exposes the parser and catalog queries. `parser.py` and `core.py`
assemble source evidence and check the catalog contract. `engines.py` selects
the rules, CRF, or neural tagger. [schemas](schemas/README.md) contains the
machine-readable contracts.

Collection and annotation code prepares datasets. Training, calibration,
experiment, and reporting modules evaluate the parser separately from
Commander. The [architecture guide](../../docs/ARCHITECTURE.md) describes the
data and evaluation flow.
