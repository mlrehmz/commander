# Development evaluation methods and results

The training pilot used separate primary and blind agent annotations, source
adjudication, and a source-only audit. Its results describe parser development
and do not establish performance on unseen tools.

[Training-pilot diagnostics](PILOT_DIAGNOSTIC.json) recover all 290 advertised flag
spellings and all 205 alias groups with both reference labels and rules labels, with
zero flagged evidence-audit issues. These examples were used to fix the assembler: the
result is a regression check, not a generalization estimate or a passed development
gate. It does not evaluate other catalog fields, model gains, confidence intervals or
resource limits. No engine qualifies for release.

