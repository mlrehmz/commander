# Experimental rules engine v2

This card documents experimental research and does not describe a released trained
model. No model weights or captured research corpus are distributed here.

# Intended use and limits

No trained model is part of this distribution. The default remains the rules engine,
whose selection scores are constant 1.0 rule scores, not calibrated probabilities or
catalog confidence. Unknown value arity, required presence, defaults, choices, and types
remain unknown unless a notation rule is implemented. Explicit value notation supplies
arity. Complete inline default markers and explicit delimited choice lists supply direct
source literals. See SEMANTIC_RULES.md.

Intended use: supplied English conventional help; file/stdin only. No command execution
or hierarchy discovery. Not validated for production precision. Known limits: unindented
option lists, unseparated short clusters, ambiguous single-space layouts,
prose-only/wrapped defaults, semantic types/required presence, duplicate-description
reconciliation, and unusual command/positional layouts may be omitted. Unsupported
sections may not always be recognized. Unknown optional semantics alone do not cause
partial.

The CRF serves as a local development baseline. The CPU-only neural tagger combines a
16-dimensional byte embedding and parallel kernel-3/kernel-5 CNNs (32 channels each)
with ten numeric features, followed by a two-layer bidirectional GRU (128 hidden
units/direction, dropout .1) and linear head. Feature-only mode removes the byte-CNN
branch while keeping the same numeric features and BiGRU. Only the first 48 bytes enter
the CNN; full source stays available to assembly. Packed sequences exclude line padding.

Inference batches at most eight 256-line windows with 32 overlap, choosing each line's
prediction from the window providing most context (earlier window wins ties). Features
are keyed by text/config hashes; payload corruption rebuilds the cache. Atomic
checkpoints save model/optimizer, Python/Torch RNG states, seed, step, elapsed budget,
feature/model config, Torch version and code revision. A smoke test proves exact
next-step recovery and revision mismatch rejection.

## Historical development comparison

The eight-page overfit gate passed in 75.1 seconds at 99.54% line accuracy. The CRF and
all three preregistered neural seeds then trained on development data; each neural seed
used a 90-minute CPU budget, two threads, and ten-minute checkpoints. The report covers
a 12-page, 3,214-line development split and uses threshold 0.0 (uncalibrated).
Checkpoint selection and evaluation both use dev, so these scores are selection-biased
rather than independent estimates.

| Engine | Line accuracy | Observed-label macro-F1 | Option precision | Option recall | Evidence audit issues |
| --- | ---: | ---: | ---: | ---: | ---: |
| CRF | 0.724 | 0.573 | 1.000 | 0.840 | 0 |
| Neural, seed 17 | 0.756 | 0.672 | 1.000 | 0.890 | 0 |
| Neural, seed 29 | 0.775 | 0.677 | 1.000 | 0.870 | 0 |
| Neural, seed 43 | 0.764 | 0.683 | 1.000 | 0.889 | 0 |

Best checkpoints occurred at steps 540, 468, and 264. The longer runs did not improve
macro-F1. A subsequent operating-point sweep selected threshold 0.0 for all five
candidates. Seed 43 led the development comparison and met the CPU resource limits on
the benchmark machine. The parser still defaults to rules. The three-seed feature-only
comparison had variable results and did not show a consistent advantage; see the
[ablation results](COMPARISON.md#feature-only-ablation). The reported comparisons use
development data and do not establish independent evaluation performance.
[Operating-point and resource results](COMPARISON.md#development-operating-points)

The captured data, manifests, model weights, and detailed per-example reports are not
distributed. A fresh checkout cannot reproduce these historical numbers. Neural line
probabilities are not record confidence; `--engine neural` remains experimental and
requires a checkpoint plus an explicit uncalibrated policy. Runtime rules never import
neural dependencies.