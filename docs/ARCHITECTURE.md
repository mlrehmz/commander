# HelpCat architecture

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
