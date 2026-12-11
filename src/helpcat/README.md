# Python package

## Commander

| Module | Owns |
| --- | --- |
| `commander.py` | CLI arguments and operation routing |
| `request_routing.py` | Tool selection, fixed recipes, and named workflow steps |
| `command_index.py` | Capture, discovery, parsing, and atomic snapshot writes |
| `catalog_cache.py` | Reading, listing, and removing saved help snapshots |
| `model_client.py` | JSON plan requests to the loopback model server |
| `model_prompts.py` | The exact system text sent with selected catalog context |
| `planning_context.py` | User inputs, allowed choices, and the schema handed to the model |
| `command_forms.py` | Usage syntax and the Option, Variant, and Form data types |
| `command_matching.py` | Rank forms and options against request words |
| `git_planning.py`, `catalog_planning.py` | Build and validate Git or catalog plans |
| `invocations.py`, `usage_rules.py` | Compile offered plans into argv and check option conflicts |
| `command_execution.py` | Terminal confirmation, child process lifetime, and exit status |
| `help_display.py` | Read option evidence and open the help inspector |
| `docker_lifecycle.py` | Docker workflows that require explicit image and container state |
| `terminal_progress.py`, `terminal_review.py` | Progress, command presentation, and the read-only help inspector |

A request selects a saved catalog, picks documented command forms, and obtains
a plan from a built-in recipe or the model. Validation turns the plan into
arguments and help excerpts. The CLI renders those arguments for review and
uses an inline prompt before execution.

Follow a request from `commander.main` to `request_routing.infer_tool`, then
`catalog_planning.catalog_preview`. The catalog planner selects choices, builds
the model request, and checks the response in separate functions. Only
`command_execution` starts the reviewed command. Its pipeline owner waits for
every stage and stops later groups when a stage fails.

The model cannot search the catalog itself. See the
[exact prompts and context selection](../../docs/MODEL_PROMPTS.md).

Add help-format support in `command_forms.py`, matching rules in
`command_matching.py`, and model transport changes in `model_client.py`.
Keep process calls out of the compiler. Saved catalog state belongs to the
index/cache modules; a model plan is a temporary proposal.

## HelpCat and research

`cli.py` exposes the parser and catalog queries. `parser.py` and `core.py`
assemble source evidence and check the catalog contract. `engines.py` selects
the rules, CRF, or neural tagger. [schemas](schemas/README.md) contains the
machine-readable contracts.

[`tagging.py`](tagging.py) defines the `LineTagger` protocol: one label and score
per source line, in the same order. Every engine uses the same source-backed
assembler. `features.py` owns bounded windows and feature caching; `training.py`
owns CPU budgets and development selection. `checkpoints.py` owns model-state
writes, validation, and recovery. `calibration.py`, `reporting.py`, and
`experiment.py` handle selection policy, metrics, and explicit research operations.

Some helper names remain available through `invocations.py` and `training.py`
for existing Python callers. These are aliases to the same implementation.
New code imports a definition from its owning module.

Collection and annotation code prepares datasets. Training, calibration,
experiment, and reporting modules evaluate the parser separately from
Commander. The [architecture guide](../../docs/ARCHITECTURE.md) describes the
data and evaluation flow.
