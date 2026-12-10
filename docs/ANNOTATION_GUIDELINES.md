# Annotation protocol

Use canonical text and Unicode character columns, not expanded tab columns. Annotate
every line, including the empty final line after a trailing newline. Labels are usage,
section_heading, option_declaration, option_continuation, description_continuation,
subcommand_declaration, positional_declaration, prose, blank, and other. Mixed
declaration and description lines use declaration labels.

Record complete catalogs with exact evidence, explicit alias groups, and supplied
command scope. Unknown fields remain null. Never fill uncertainty from a model. The
reference must pass validate_catalog. Record the source hash, labels, reference,
annotator identity, producer type, adjudication status, blind-pass identity, and
source-based decisions. A blind pass must not see initial labels or model predictions.

For a wrapped option declaration, label its first physical line option_declaration. A
later line that prints another option name and its description is also
option_declaration; use option_continuation when it continues declaration syntax without
a new option name. Lines that continue only the description use
description_continuation. A finite set of command names is a subcommand_declaration,
even when a formatter prints it under “positional arguments”; do not duplicate that set
as positionals.

For research evaluation, use source-reviewed projects, leakage groups, separate
train/development/test tracks, blind duplicate annotation, independent source audit, and
a frozen hash-bound manifest. Synthetic descendants belong only in training. Do not
claim human gold for agent-produced annotations. Corpus validation does not replace
annotation or source review.

Create positional records from explicit argument or positional declaration sections and
rows. Usage syntax alone is not enough: placeholders can represent grammar, subcommands,
or operands, and this schema does not preserve optionality or repetition. Keep
advertised commands in the subcommand field; do not add generic COMMAND or ARGS
placeholders as positionals.

Manifest v1 is an object with version, frozen, and entries. Entries require stable
project and leakage-group identity, split, input and annotation paths, content hashes,
command path, source evidence, and capture metadata. Paths must remain within the corpus
root. Missing metadata is explicitly null. Template descendants and copied projects
belong to the same leakage group.

## Source-only packet workflow

Prepare each annotation pass separately and use a distinct annotator identity. The
preparer must not load a tagger or fill labels or reference records. Start a blind pass
from the source capture, not from a primary packet. A local workflow can use paths such
as:

```sh
uv run python -m helpcat.annotation prepare "$CAPTURE" \\
  --command "$COMMAND" --annotator reviewer-id --producer human --output "$PRIMARY_PACKET"
uv run python -m helpcat.annotation compare "$PRIMARY_PACKET" "$BLIND_PACKET"
```

The comparison checks source and scope, distinct identities, labels, complete record
values, and exact evidence. It reports disagreements but does not adjudicate
automatically. Record a source-based decision for each disagreement. Identity fields
cannot prove that a pass was genuinely blind; that is an audit obligation. Preserve
original drafts and bind approvals to their hashes.

For wrapped declarations, compact short-option aliases, defaults, choices, and
positional syntax, distinguish literal source text from normalized values. Keep the
exact source spans and document every deterministic transformation. Unknown semantics
remain unknown unless the help notation supports a specific inference.