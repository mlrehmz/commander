# HelpCat

HelpCat is a Python package and reproducible pipeline for turning supplied command-line
help into structured catalogs with source evidence. The collection workflow records how
help was obtained, binds inputs to hashes and receipts, normalizes text, and validates
source-linked annotations and manifests.

This pipeline-focused change adds code, synthetic examples, tests, plans, and collection
metadata. It does not add expansion capture payloads or annotation records. The existing
repository baseline is unchanged.

## Try the parser

Requires Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --locked --no-dev
uv run --locked --no-dev helpcat parse examples/demo-help.txt --command helpecho
```

The sample input is synthetic. The CLI does not execute the documented command; each
extracted field keeps its literal text and source span.

## Extraction pipeline

1. Define the source, version, command path, and bounded invocation in a reviewed
collection plan. 2. Collect help in a pinned, offline, non-root environment with time
and output limits. Preserve the original bytes and a receipt containing the source,
command, environment, and SHA-256. 3. Build an inventory and provisional manifest with
the scripts under [`collection/expansion`](collection/expansion/README.md). 4. Record
annotations separately, link them to exact source spans, and audit those references
before admitting a page to a split. 5. Run the repository checks with `make check`.

See [collection controls](collection/README.md), the [data-safety contract](docs/DATA_SAFETY.md), and the [receipt schema](corpus/contracts/capture-receipt.schema.json).

## License and collected material

HelpCat's original code is licensed under MIT. Captured third-party help and other
source-derived material keep their own terms; check redistribution rights for each
source before publishing captures or annotations.