# Commander and HelpCat architecture

Commander selects documented command forms, builds a proposed argv list, and shows
it before execution. HelpCat supplies the source-backed help catalog. The
[package guide](../src/helpcat/README.md) maps each stage to its source module.

HelpCat accepts a help page and its command path. Its CLI reads the page from a file or stdin. Python callers use `parse_help`. Both return the same versioned catalog.

## From help text to catalog
![HelpCat extraction architecture](assets/helpcat-pipeline.svg)

| Stage | Responsibility |
| --- | --- |
| Normalize | Convert the input to canonical text and record provenance. Line and column offsets refer to this text. |
| Classify | Label each line as usage, an option declaration, a description continuation, or another supported role. Rules, CRF, and neural taggers implement this stage. |
| Assemble | Use the labels and current page to group aliases, attach descriptions, resolve explicit value notation, and preserve evidence spans. |
| Validate | Check the catalog schema and the fidelity of its evidence spans. The CLI can then serialize the catalog or query a saved catalog by flag spelling. |

Every source-derived field records the literal text, normalized value, and transformation. Unknown semantics remain null. Ambiguous and unsupported input produces diagnostics, and the catalog status distinguishes complete, partial, and failed extraction.

## Engines

The default rules engine works with runtime dependencies alone. The CRF and CPU neural tagger are optional research engines. All three share assembly and validation, so the comparison measures differences in line labeling through the same extraction pipeline.

The neural tagger uses a character CNN and a bidirectional GRU. The CNN sees the first 48 UTF-8 bytes per line, while assembly retains the entire canonical line. The tagger merges overlapping windows by choosing the prediction with more surrounding context. Its optional cache reuses features for identical canonical text and feature settings. Resumable checkpoints preserve model, optimizer, and random-number state.

## Data and evaluation

Capture receipts and adjudicated annotations bind reference records to particular source bytes. The manifest groups related projects and restricts routine development to train and development payloads. The registered experiment evaluates the assembled catalog and its evidence as well as line labels. [Experiment protocol](PREREGISTRATION.md) · [Development results](COMPARISON.md)

## Where Commander fits

HelpCat supplies documented options and arguments to Commander. The [terminal demo](COMMANDER.md#git-demo) indexes installed Git help with the default rules parser. A
few supported requests use the saved catalog directly. Other supported requests can use
a local model to propose a structured plan.

```mermaid
flowchart LR
    Help["Installed tool help"] --> Catalog["HelpCat parser and saved catalog"]
    Request["User request"] --> Plan["Built-in rules or local model"]
    Catalog --> Plan
    Catalog --> Validate["Check supported command forms"]
    Plan --> Validate
    Validate --> Review["Show command and supporting help"]
    Review --> Confirm{"User confirms execution?"}
    Confirm -->|Yes| Run["Run command"]
    Confirm -->|No| Stop["End review"]
```

The HelpCat CLI also accepts supplied help and queries saved catalogs directly.

## State and process owners

| Boundary | Owner | Contract |
| --- | --- | --- |
| Saved help | `command_index.py`, `catalog_cache.py` | Validate snapshots before use; replace complete files atomically |
| Usage syntax | `command_forms.py` | Return a supported `Form`, or leave unknown syntax unsupported |
| Candidate selection | `command_matching.py`, `request_routing.py` | Rank saved forms before the model call; report ambiguous tool matches |
| Model inputs | `planning_context.py`, `model_prompts.py` | Bind request values and provide the allowed JSON shape and selected help |
| Model transport | `model_client.py` | Send two messages to loopback with a timeout and response-size limit |
| Plan admission | `git_planning.py`, `invocations.py`, `catalog_planning.py` | Reject invalid or unoffered choices before review |
| Execution | `command_execution.py`, `docker_lifecycle.py` | Confirm in the terminal, own children, wait for results, and apply explicit cleanup rules |
| Progress | `terminal_progress.py` | Lock terminal writes; stop and join spinner threads on context exit |
| Model checkpoints | `checkpoints.py` | Validate loaded data and atomically replace written files |

Catalog-derived forms and model proposals are temporary values. They do not become
new saved help. A confirmed process can change external state; preview and help
inspection do not run its argv. Help capture itself runs trusted installed tools
under bounded capture controls. It is separate from the container collection
sandbox used for reviewed research inputs.

## Extension seams and failure behavior

New help layouts belong in the form parser; request word matching belongs in the
matcher. A new line-label algorithm implements `LineTagger` and keeps the shared
assembler and evidence checks. Prompt wording has one owner in `model_prompts.py`.
See [the model request contract](MODEL_PROMPTS.md) for exact templates and limits.

The compiler returns argv and help notes without starting a process. The execution
owner prints a quoted representation, but starts processes with argv directly.
It waits for all pipeline stages and propagates failure before later `&&` groups.
A failed capture does not overwrite a conflicting successful capture. A failed
checkpoint write keeps the previous file. A failed optimizer restore can leave a
partly restored model; callers must retry with fresh model and optimizer objects.

Schema checks and source evidence cover recognized syntax. They do not prove the
user's intended effect, provide a sandbox for confirmed host commands, or establish
general accuracy across all tools. The supported request examples and limits are
documented in the [terminal guide](COMMANDER.md).
