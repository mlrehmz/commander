# Dataset datasheet: historical training pilot

This datasheet summarizes the research data used during HelpCat development. It
documents methods and limits; the underlying captures, annotations, and manifests
are not included in this publication because their redistribution terms were not
established. The only data fixture shipped here is synthetic and is not a
research dataset.

## Summary

The historical pilot contained root help pages from ten command-line projects:
973 canonical lines, 205 option records, and 290 advertised option spellings.
All pages were assigned to training. The pilot had no development or test pages
and cannot support a generalization or release-accuracy claim.

## Collection and annotation

Collection used source and command plans, content hashes, and isolated bounded
execution. References were source-reviewed and adjudicated. Agent-produced
annotations are not human gold. Blind review and adjudication records were
maintained separately from model predictions.

The general capture and receipt schema is the [capture receipt schema](../corpus/contracts/capture-receipt.schema.json).
Project-specific capture records, source pages, annotation packets, and manifests
are excluded from this repository. Reuse of the methods requires independently
authorized source data and source-specific redistribution review.

## Intended use and limitations

The pilot was a training regression fixture for parser development. Results from
it do not estimate performance on unseen tools, tool families, or users. Research
comparisons are reported in [COMPARISON.md](COMPARISON.md); they are historical
results and cannot be reproduced from this checkout alone.

The sample in [examples/synthetic-corpus](../examples/synthetic-corpus/) exists
only for tests and tutorials. Do not use it for training, evaluation, or claims
about real command-line help.
