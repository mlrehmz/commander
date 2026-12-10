# Collection planning and manifest pipeline

This directory contains scripts for turning reviewed plans and capture receipts
into inventories and manifests. Receipts bind each capture to its source,
command, environment, and content hash.

## Pipeline

1. Review project identity, command scope, source family, and proposed split.
2. Capture help using the plan and the controls in
   [`collection/README.md`](../README.md).
3. Preserve the raw bytes and receipt separately. Confirm that the receipt hash
   matches the captured input before processing it.
4. Use `prepare_dataset.py` to inventory captures and check duplicate and
   cross-split candidates.
5. Use `prepare_experiment_manifest.py` to select eligible captures and link
   source-audited annotations. It does not read closed-split payloads while
   building a training manifest.
6. Validate the generated manifest with HelpCat before evaluation.

The repository includes the pipeline code and schemas, but no project plans,
capture receipts, raw help text, or annotation records. The synthetic fixture in
`examples/synthetic-corpus/` exists only to exercise the parser and audit logic;
it is not suitable for training or evaluation. To run the expansion scripts,
provide independently reviewed inputs and keep their licenses and redistribution
permissions separate from the MIT-licensed source code.

From a fresh checkout, run the repository checks with `make check`. Collection
requires Podman and the collection-specific locked dependencies. See the
[collection design](../../docs/COLLECTION_DESIGN.md) and
source-specific data contract.
