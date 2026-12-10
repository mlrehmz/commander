# Historical development comparison

This report records development research performed with local captures, annotations,
manifests, and checkpoints. Those inputs and model artifacts are not included in this
publication because their redistribution terms were not established. The reported
figures are historical development results, not independent release evaluations, and
cannot be reproduced from this checkout alone. The included synthetic fixture is not the
research dataset.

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
performance. The expanded manifest, annotations, raw sources, model weights, and
detailed per-example reports are not included in this publication.

The CRF and three neural seeds were trained on the training split and evaluated on the
12 development pages. Neural checkpoint selection also used this split, so the numbers
below are not independent estimates. Neural training used 90 minutes per seed, two CPU
threads, and ten-minute checkpoints; its overfit gate passed at 99.54% line accuracy in
75.1 seconds.

For a separately authorized corpus, these commands illustrate the research workflow. Set
AUTHORIZED_MANIFEST to its manifest path and AUTHORIZED_MIXED_MANIFEST to a writable
output path before running them:

```sh
uv sync --locked --all-groups
uv run --locked --group dev --group research --group neural \
  python -m helpcat.experiment train-crf \
  --manifest "$AUTHORIZED_MANIFEST" \
  --output artifacts/expansion-crf.model
uv run --locked --group dev --group research --group neural \
  python -m helpcat.experiment train-neural \
  --manifest "$AUTHORIZED_MANIFEST" \
  --output-dir artifacts/expansion-neural
uv run --locked --group dev --group research --group neural \
  python collection/expansion/evaluate_dev.py \
  --manifest "$AUTHORIZED_MANIFEST" \
  --engine neural --model artifacts/expansion-neural/seed-17-best.pt \
  --output artifacts/expansion-neural/seed-17-dev.json
```

Repeat the final evaluator command for seeds 29 and 43 and for `--engine crf` with the
CRF model path. Add `--resume` only after an interrupted neural run; do not reuse
checkpoints from another code revision.

### Feature-only ablation

Run the same three-seed protocol without character CNN inputs:

```sh
uv run --locked --group dev --group neural python -m helpcat.experiment train-neural \
  --manifest "$AUTHORIZED_MANIFEST" --no-cnn \
  --output-dir artifacts/neural-no-cnn
```

The command runs the standard eight-page overfit gate, then trains the feature-only
BiGRU for up to 90 minutes per seed. It keeps the feature geometry, lexical inputs,
data, optimizer, and checkpoint selection fixed. Evaluate the resulting checkpoints with
the same development evaluator and threshold sweep.

All three feature-only seeds completed their 90-minute budgets. Their best checkpoints
were selected on the same 12-page development split used below; these are development
comparisons, not independent estimates. The sweep selected threshold 0.0 for every seed,
with pooled option precision 1.000 and zero evidence-audit issues. No false-positive
spellings appeared at any tested threshold.

| Seed | Model | Accepted flag records | Pooled option recall | Project-macro option recall |
| --- | --- | ---: | ---: | ---: |
| 17 | CNN | 848 | 0.890 | 0.789 |
| 17 | Feature-only | 811 | 0.858 | 0.777 |
| 29 | CNN | 823 | 0.870 | 0.715 |
| 29 | Feature-only | 821 | 0.868 | 0.785 |
| 43 | CNN | 847 | 0.889 | 0.822 |
| 43 | Feature-only | 824 | 0.870 | 0.783 |

Across the three seeds, feature-only mean project-macro recall was 0.782, compared with
0.775 for CNN; its mean pooled option recall was 0.865, compared with 0.883. The
project-macro result was higher for feature-only on seed 29 and lower on seeds 17 and
43. This small development comparison shows no consistent advantage for either
architecture.

### Real-only versus mixed training

The mixed-data ablation adds one deterministic indentation descendant for each real
training project. The generator copies labels from each source-audited parent, adds one
to three leading spaces to nonblank lines, and shifts every evidence span by the same
amount. Each descendant keeps its parent's project and leakage group and remains in
`train`; the real-only manifest is unchanged. The output captures, annotations, and
manifest are ignored local artifacts.

Build the mixed manifest and run the same three-seed protocol:

```sh
uv run --locked --group dev python collection/expansion/synthesize_training_layouts.py \
  --manifest "$AUTHORIZED_MANIFEST" \
  --output "$AUTHORIZED_MIXED_MANIFEST" \
  --seed 17 --max-spaces 3
uv run --locked --group dev --group research --group neural \
  python -m helpcat.experiment train-neural \
  --manifest "$AUTHORIZED_MIXED_MANIFEST" \
  --output-dir artifacts/expansion-neural-mixed-indent-v1
```

This controlled geometry augmentation measures whether the training-only descendants
help on the unchanged development pages. No mixed-run metrics are reported here.

### Rules backstop

The local option-backstop study has a repository-owned nested runner. It loads only
`train` payloads, connects projects and shared leakage groups before making three outer
folds, and uses a separate grouped inner validation subset for checkpoint selection. The
outer fold is never used for checkpoint selection:

```sh
uv run --locked --group dev --group research --group neural \
  python collection/expansion/cv_rules_backstop.py \
  --manifest "$AUTHORIZED_MANIFEST" \
  --output-dir artifacts/helpcat-rules-backstop-cv \
  --budget-seconds 600
```

The runner compares the neural tagger with one fixed, experimental rules-option
backstop. Its outputs remain in ignored local artifacts. For an end-to-end development
operating-point sweep, use:

```sh
uv run --locked --group dev --group research --group neural \
  python collection/expansion/calibrate_dev.py \
  --manifest "$AUTHORIZED_MANIFEST" \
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
evidence for each catalog state. Local manifests, captures, annotations, model files,
and detailed per-example scores are not distributed with this repository.

| Engine | Dev line macro-F1 | Dev option precision | Dev option recall | Evidence audit issues |
| --- | ---: | ---: | ---: | ---: |
| CRF | 0.573 | 1.000 | 0.840 | 0 |
| Neural, seed 17 | 0.672 | 1.000 | 0.890 | 0 |
| Neural, seed 29 | 0.677 | 1.000 | 0.870 | 0 |
| Neural, seed 43 | 0.683 | 1.000 | 0.889 | 0 |

### Catalog error analysis

The development evaluator pools pages within each project before computing project
averages. It reports percentile intervals from 2,000 project resamples, per-formatter
option scores, and page status counts. Alias groups match by complete alias set and
command scope. Field accuracy uses exactly matched groups with a known reference value,
counts missing values as errors, and reports unsupported additions separately.
Description comparison normalizes whitespace.

For seed 43, the development interval for pooled spelling recall was 72.5–97.7% across
12 projects. The sample contained zero spelling false positives, so resampling it
produced a degenerate precision interval. The model matched 786 of 897 reference alias
groups exactly and returned eight partial catalogs out of 12 pages. Among matched
groups, seven arity values and six choice lists had no corresponding value in the
reference. These diagnostics describe the development split used for selection.

The calibration report also records a risk–coverage curve. Coverage divides accepted
option spellings by all spellings assembled at threshold 0. Risk is one minus
exact-spelling precision among accepted spellings. Each point keeps both denominators
and the false-positive spelling count.

The evaluator retains up to 100 source-linked error examples with a deterministic
round-robin sample across error types. This development sample shows the kinds of errors
each engine makes; the full counters and field metrics above use every page.

| Sampled error kind | CRF | Neural, seed 43 |
| --- | ---: | ---: |
| Missed declarations | 49 | 38 |
| Alias grouping | 34 | 39 |
| Semantic inference | 14 | 15 |
| Description attachment | 3 | 8 |

Seed 43 recovered more spellings and complete alias groups, with more misgrouped aliases
and description errors. Both engines returned four complete and eight partial catalogs.
These are development-only counts. Semantic-inference counts measure disagreements with
the current reference, not necessarily model mistakes. The development reference did not
make one value and choice distinction explicit, so this category is provisional.

## Development operating points

The development sweep selected a threshold of 0.0 for rules, CRF, and all three neural
checkpoints. Each point reached 1.000 pooled option precision, emitted at least 500 flag
records, and had zero evidence audit findings. Recall averaged over projects is the
registered selection metric.

The CRF sweep tested 1,805 cutoff points and the seed 43 sweep tested 1,843. Both
retained every assembled spelling at the selected threshold with no false positive
spellings in this development sample. The curve therefore showed no observed risk and
coverage tradeoff. The zero false-positive count also makes precision intervals
uninformative for release assurance.

| Engine | Accepted flag records | Project-macro option recall |
| --- | ---: | ---: |
| Rules | 548 | 0.708 |
| CRF | 789 | 0.763 |
| Neural, seed 17 | 848 | 0.789 |
| Neural, seed 29 | 823 | 0.715 |
| Neural, seed 43 | 847 | 0.822 |

Seed 43 leads CRF by 5.9 percentage points of project-macro recall. A paired resource
check compared its CNN checkpoint with the feature-only seed 43 checkpoint on an Intel
Core i5-8250U running Linux and Python 3.13.16. Each run used two CPU threads, no
feature cache, 10 warm-up calls, and 100 measured calls per page group.

| Model | Warm p95, up to 200 lines | Warm p95, over 200 lines | Peak RSS | Checkpoint | Cold CLI |
| --- | ---: | ---: | ---: | ---: | ---: |
| CNN, seed 43 | 65.4 ms | 259.7 ms | 438 MiB | 5.34 MiB | 2.30 s |
| Feature-only, seed 43 | 65.7 ms | 256.8 ms | 438 MiB | 4.68 MiB | 2.30 s |

This single paired check showed a smaller feature-only checkpoint but no clear latency
or RSS reduction. Treat these as local development measurements, not performance
guarantees.

```sh
uv run --locked --group dev --group neural python collection/expansion/benchmark_dev.py \
  --manifest "$AUTHORIZED_MANIFEST" \
  --model artifacts/expansion-neural/seed-43-best.pt --threshold 0
uv run --locked --group dev --group neural python collection/expansion/benchmark_dev.py \
  --manifest "$AUTHORIZED_MANIFEST" \
  --model artifacts/neural-no-cnn/seed-43-best.pt --threshold 0
```

In this sample, seed 43 had the highest project-macro recall among the reported
candidates. The measurements are specific to the development split and do not establish
performance on unseen tools. No held-out evaluation is reported.