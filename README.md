# HelpCat

HelpCat turns command-line help into a searchable JSON catalog of options, arguments, and advertised subcommands. Each extracted field points back to the text that supports it. HelpCat is the parsing component of **Commander**, a terminal assistant project for explaining shell commands and building them from plain language.

[Quick start](#quick-start) · [How it works](#how-it-works) · [Development results](#development-results) · [Documentation](docs/README.md)

## Quick start

From the repository root, with Python 3.13 and [uv](https://docs.astral.sh/uv/):

```sh
uv sync --locked
cat <<'DEMO' | uv run helpcat parse - --command demo > catalog.json
Usage: demo [OPTIONS]

Options: -v, --verbose Show progress. DEMO uv run helpcat query catalog.json
--flag=--verbose ```

The query returns the grouped aliases `-v` and `--verbose`, the description `Show progress.`, and their source spans. Pass a file path in place of `-` to parse a saved help page. Python callers can use `helpcat.parse_help` for the same catalog.

## How it works

1. Normalize the supplied text and retain source provenance. 2. Classify lines with
layout rules, a CRF, or a compact CPU neural tagger. 3. Assemble all three engines’
predictions with the same deterministic parser and validate the catalog against a
versioned schema.

The parser handles grouped aliases, wrapped descriptions, and common value notation. It reports ambiguous input and leaves unsupported fields unknown. Parsing operates on the supplied text and does not execute the documented command. See the [architecture](docs/ARCHITECTURE.md) for component boundaries.

## Development results

On 12 local development pages, the CRF recovered **84%** of reference option spellings. Three neural runs recovered **87–89%**. All four runs returned **100% observed option precision** on that split. With reference line labels supplied, the shared assembler recovered **90.7%** of option spellings. [Comparison and methodology](docs/COMPARISON.md)

The leading neural run improved average recall across projects by **5.9 percentage
points** over CRF. A paired development benchmark measured about **66 ms warm p95** on
pages up to 200 lines. [Comparison and methodology](docs/COMPARISON.md) includes the
feature-only results. These development measurements are not an independent evaluation
or release qualification.

A three-seed feature-only ablation showed variable results and no consistent advantage over the CNN model on this same development split. [Comparison and methodology](docs/COMPARISON.md)

The repository includes a small, source-audited, agent-annotated training pilot. It does
not provide a full independent evaluation dataset.

## Explore the repository

- [Documentation index](docs/README.md) for the architecture, experiment protocol, and
data. - [Model card](docs/MODEL_CARD.md) for intended use, current results, and
limitations. - [Catalog specification](docs/SPEC.md) for the output contract and
evaluation criteria. - [Contributor setup](docs/DEPENDENCIES.md) for development and
optional model dependencies.

Run `make check` for lint, tests, and manifest validation after installing the development dependencies.
