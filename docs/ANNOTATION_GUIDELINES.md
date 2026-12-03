# Annotation protocol v1

Use canonical text and Unicode character columns, not expanded tab columns. Annotate
every line, including the empty final line after a trailing newline. Labels: usage,
section_heading, option_declaration, option_continuation, description_continuation,
subcommand_declaration, positional_declaration, prose, blank, other. Mixed
declaration/description lines use declaration labels.

Record complete catalogs with exact evidence, explicit alias groups and supplied command
scope. Unknown fields remain null. Never fill uncertainty from a model. The reference
field must pass validate_catalog. Record canonical_sha256, labels, reference, annotator,
producer (human or agent), adjudicated, blind_pass identity, and adjudication notes. A
blind pass must not see initial labels or predictions.

For a wrapped option declaration, label its first physical line `option_declaration`. A
later line that prints another option name and its description is also
`option_declaration`; use `option_continuation` when it continues declaration syntax
without a new option name. Lines that continue only the description use
`description_continuation`. A finite set of command names remains a
`subcommand_declaration` even when a formatter prints it under “positional arguments”;
do not duplicate that set as positionals.

Pilot ten difficult pages; double-annotate >=20% of projects; audit independently of
predictions. No silver references in evaluation. No human-gold claims for agent
annotations. Validate rendered synthetic spans before accepting them; synthetic examples
and descendants belong only in training. Freeze test manifests after adjudication and
retain hashes. Corpus validation does not replace this audit.

Create positional records from explicit argument or positional declaration sections and
rows. Usage syntax alone is not enough: its placeholders can be grammar, subcommand, or
operand notation, and this schema does not preserve optionality or repetition. Keep
advertised commands in `subcommands`; do not add generic `COMMAND` or `ARGS`
placeholders as positionals.

Manifest v1 is an object with version=1, frozen=false/true, and entries. Entries require
id, project, leakage_group, family, split, input, annotation, raw_sha256, command_path,
tool_version, source_url, license_evidence, locale, terminal_width, and synthetic. Paths
are relative to the manifest directory, inside corpus/. Document missing capture
metadata explicitly as null. Project identity must be stable across forks and template
descendants; put those in one leakage group.

## Source-only packet workflow

Prepare each pass separately, with a distinct annotator. The preparer never loads a
tagger or fills labels or reference records. Start the blind pass from the capture, not
from the primary packet. Set `blind: true` on that separate packet.

```sh
uv run python -m helpcat.annotation prepare corpus/intake/hatch-root.txt \
  --command hatch --annotator reviewer-id --producer human --output /tmp/hatch-review.json
uv run python -m helpcat.annotation compare \
  corpus/annotations/primary/hatch-root.json /tmp/hatch-review.json
```

The comparison checks source and scope, distinct identities, labels, complete record
values, and exact evidence. It reports disagreements but does not adjudicate them.
Record source-based decisions before marking references adjudicated. Identity fields
cannot prove that a pass was blind; that remains an audit responsibility. Adjudicated
references are training-pilot material, not human gold or final evaluation data.

## Source audit and evidence fidelity

Prepare annotation packets with the public annotation command. Keep primary and
blind drafts separate, record each source-based adjudication, and bind decisions
to the exact draft hashes. Preserve original drafts.

The pilot exposed alias spans that match `-q` inside `--quiet` rather than the
separately printed `-q`. Substring fidelity is necessary but insufficient: use
`audit_catalog` for token boundaries, transformations and provenance. Delimited literal
defaults/choices can be annotated directly as strings. `None` as printed is distinct
from unknown. Bracketed pipe alternatives leave value arity unknown without formatter
knowledge. Wrapped description normalization collapses all whitespace, not just
newlines. Keep exact literals and discontinuous spans.

Source-audit hashes and annotation-packet hashes prevent changed data from
reusing an older approval. Evaluation data requires an independent source audit
and frozen splits.