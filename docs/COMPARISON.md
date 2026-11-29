# First comparison results

The first local development comparison is complete; no release or held-out result is
available. The ten-page collection and annotation pilot is complete, including
independent primary/blind agent passes, source adjudication and source-only audit. The
pilot is training data, not human gold.

[Training-pilot diagnostics](PILOT_DIAGNOSTIC.json) recover all 290 advertised flag
spellings and all 205 alias groups with both reference labels and rules labels, with
zero flagged evidence-audit issues. These examples were used to fix the assembler: the
result is a regression check, not a generalization estimate or a passed development
gate. It does not evaluate other catalog fields, model gains, confidence intervals or
resource limits. No engine qualifies for release.

## Local expansion and learned baselines

A separate 49-page expansion across 48 projects passed the reference-label assembler
gate on 12 development pages: option precision 1.000, recall 0.907, and zero
evidence-audit issues. This oracle-label gate isolates the assembler; it is not model
performance. The expanded corpus, annotations, model weights, and detailed reports are
not included in this source distribution.

The CRF and three neural seeds were trained on the training split and evaluated on the
12 development pages. Neural checkpoint selection also used this split, so the numbers
below are not independent estimates. Neural training used 90 minutes per seed, two CPU
threads, and ten-minute checkpoints; its overfit gate passed at 99.54% line accuracy in
75.1 seconds.

To reproduce after the expanded corpus has been separately admitted locally:

```sh
uv sync --locked --all-groups
uv run --locked --group dev --group research --group neural \
  python -m helpcat.experiment train-crf \
  --manifest corpus/manifests/expansion-local.json \
  --output artifacts/expansion-crf.model
uv run --locked --group dev --group research --group neural \
  python -m helpcat.experiment train-neural \
  --manifest corpus/manifests/expansion-local.json \
  --output-dir artifacts/expansion-neural
uv run --locked --group dev --group research --group neural \
  python collection/expansion/evaluate_dev.py \
  --manifest corpus/manifests/expansion-local.json \
  --engine neural --model artifacts/expansion-neural/seed-17-best.pt \
  --output artifacts/expansion-neural/seed-17-dev.json
```

Repeat the final evaluator command for seeds 29 and 43 and for `--engine crf` with the
CRF model path. Add `--resume` only after an interrupted neural run; do not reuse
checkpoints from another code revision.

The local option-backstop study has a repository-owned nested runner. It loads only
`train` payloads, connects projects and shared leakage groups before making three outer
folds, and uses a separate grouped inner validation subset for checkpoint selection. The
outer fold is never used for checkpoint selection:

```sh
uv run --locked --group dev --group research --group neural \
  python collection/expansion/cv_rules_backstop.py \
  --manifest corpus/manifests/expansion-local.json \
  --output-dir artifacts/helpcat-rules-backstop-cv \
  --budget-seconds 600
```

The runner compares the neural tagger with one fixed, experimental rules-option
backstop. Its outputs remain in ignored local artifacts. For an end-to-end development
operating-point sweep, use:

```sh
uv run --locked --group dev --group research --group neural \
  python collection/expansion/calibrate_dev.py \
  --manifest corpus/manifests/expansion-local.json \
  --model artifacts/expansion-neural/seed-17-best.pt \
  --output artifacts/helpcat-rules-backstop-dev.json \
  --rules-option-backstop \
  --cache-dir artifacts/helpcat-feature-cache
```

Use `--engine rules` without `--model` for the rules baseline, or `--engine crf --model
artifacts/expansion-crf.model` for the CRF baseline. Both use the same development split
and selection criteria.

The sweep evaluates cutoff boundaries where the assembled catalog can change. It
measures flag precision, accepted records, and project-macro recall, and audits the
evidence for each catalog state. These checkpoints were selected on the same dev split,
and the calibration, resource, and freeze requirements apply. The underlying
manifests, captures, annotations, model files, and detailed scores are not distributed.

| Engine | Dev line macro-F1 | Dev option precision | Dev option recall | Evidence audit issues |
| --- | ---: | ---: | ---: | ---: |
| CRF | 0.573 | 1.000 | 0.840 | 0 |
| Neural, seed 17 | 0.672 | 1.000 | 0.890 | 0 |
| Neural, seed 29 | 0.677 | 1.000 | 0.870 | 0 |
| Neural, seed 43 | 0.683 | 1.000 | 0.889 | 0 |

The neural checkpoints improved recall over CRF, with seed recalls from 0.870 to 0.890.
The 0.90 requirement applies to the oracle-label assembler gate, not to learned-model
selection. Model selection still requires calibration to maximize per-tool recall under
the preregistered precision and coverage limits; this run used an uncalibrated threshold
of 0.0 and does not establish a qualifying engine. Best steps were 540, 468, and 264;
extending training to the full budget did not improve macro-F1. The result supports
further error analysis and data-quality review, not release selection. Held-out payloads
remain unopened. Three Cobra capture attempts are unavailable.

No engine qualifies for release under the registered conditions, and no independent
performance claim is made.

Implemented: canonicalization, shared assembler, rules baseline, CRF I/O and training
primitive, manifest validation, oracle-label development gate, bounded offline container
collection, license receipts, independently audited source-only annotations,
token/provenance/transformation audits and hash-bound admission. CPU neural
architecture/inference, overlapping windows, versioned feature cache with corruption
checks, and atomic model/optimizer/RNG checkpoints are implemented and smoke tested.
They were trained and evaluated on the local expansion described above; results remain
development-only and do not qualify an engine for release.

