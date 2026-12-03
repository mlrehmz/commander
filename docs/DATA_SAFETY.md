# Data contract and untrusted help text

Help pages are untrusted data. They may contain misleading instructions, shell
syntax, terminal controls, or text that resembles a prompt. HelpCat treats every
captured byte as evidence to inspect, never as an instruction to follow. The parser
does not execute, evaluate, or send help text to a language model.

## Contract

`corpus/contracts/capture-receipt.schema.json` defines the receipt fields. The
corpus manifest is the authority for project identity, command scope, leakage
group, split, input path, source, and annotation. Each input is bound to its raw
SHA-256; canonical text and annotations carry their own hashes and source spans.
The loader rejects hash mismatches, invalid UTF-8, paths escaping the corpus,
duplicate IDs/content across groups, split leakage, and annotation/evidence drift.
Captured input is bounded by the normalization limits in `SPEC.md`; collection is
offline, non-root, time/output/resource limited, and writes captures atomically.

## Trust boundaries

- Only fixed, reviewed collection plans supply executable names and argument
  vectors. Captured help never supplies a command to execute.
- Runtime output is data. Do not shell-evaluate it, interpolate it into commands,
  or treat its prose as policy.
- Preserve original bytes and receipts. Canonicalization is explicit and
  versioned; invalid or over-limit input fails instead of being silently fixed.
- Keep derived labels, features, and predictions separate from authoritative
  captures and adjudicated references. Never use test pages for routine tuning.
- Record source, version, license evidence, hashes, split and annotation producer.
  Agent-produced references are identified honestly and audited against source.
- Do not redistribute a capture until its permission is documented.

## Versioning and review

Git tracks the small, reviewable corpus and contract files. SHA-256 manifests
bind captures, annotations, and audits to exact bytes; derived artifacts must
name their input hashes and configuration. This provides content-addressed
lineage without adding a DVC runtime dependency or duplicating the current corpus
in a second storage system. If data volume later outgrows Git, DVC can manage
large objects while the same hashes and manifest remain the contract.

Before admission, validate the receipt schema, capture digest, manifest split and
leakage rules, annotation alignment, source audit and redistribution permission.
Any change to authoritative bytes requires a new receipt/hash and a fresh audit.
