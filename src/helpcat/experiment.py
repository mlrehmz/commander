"""Development gates. Final evaluation is deliberately inaccessible here."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .core import validate_catalog
from .corpus import load_manifest, require_full_corpus
from .parser import ParserEngine, assemble, parse_help
from .audit import audit_catalog


def identities(catalog):
    """Return invocation-scope and flag-spelling pairs from a catalog."""
    return {
        (tuple(catalog["command_path"]), alias["value"])
        for flag in catalog["flags"]
        for alias in flag["aliases"]
    }


def flag_counts(prediction, reference):
    """Count matching, extra, and missing flag identities."""
    expected, actual = identities(reference), identities(prediction)
    return {
        "tp": len(actual & expected),
        "fp": len(actual - expected),
        "fn": len(expected - actual),
    }


def rates(counts):
    """Return precision and recall; use None when a rate has no support."""
    tp, fp, fn = (counts[k] for k in ("tp", "fp", "fn"))
    return {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "accepted": tp + fp,
    }


def assembler_gate(pages):
    """Check assembly on reference labels from selected development pages.

    This isolates the assembler from model label errors. It does not test
    model accuracy on held-out tools."""
    totals = dict(tp=0, fp=0, fn=0)
    evidence_audit_issues = 0
    per_page = []
    for entry, source, annotation in pages:
        reference = validate_catalog(annotation["reference"])
        if reference["command_path"] != entry["command_path"] or reference["source"] != source:
            raise ValueError("reference source or scope mismatch")
        prediction = assemble(
            source,
            tuple(entry["command_path"]),
            [(label, 1.0) for label in annotation["labels"]],
            ParserEngine(),
        )
        counts = flag_counts(prediction, reference)
        issues = audit_catalog(prediction)
        evidence_audit_issues += len(issues)
        for key in totals:
            totals[key] += counts[key]
        per_page.append(
            {
                "id": entry["id"],
                **counts,
                "evidence_audit_issues": len(issues),
                "evidence_audit_findings": issues,
            }
        )
    metrics = rates(totals)
    passed = (
        bool(pages)
        and metrics["precision"] is not None
        and metrics["recall"] is not None
        and metrics["precision"] >= 0.99
        and metrics["recall"] >= 0.90
        and evidence_audit_issues == 0
    )
    return {
        "gate": "assembler",
        "passed": passed,
        "pages": len(pages),
        "evidence_audit_issues": evidence_audit_issues,
        **totals,
        **metrics,
        "per_page": per_page,
    }


def pilot_diagnostic(pages):
    """Compare rules and reference labels on training pages only.

    Reject other splits. These counts are regression diagnostics and do
    not qualify an engine for release."""
    if any(entry["split"] != "train" for entry, _, _ in pages):
        raise ValueError("pilot diagnostics accept training pages only")
    engines = {
        name: {
            "counts": dict(tp=0, fp=0, fn=0),
            "flag_records": 0,
            "exact_alias_groups": 0,
            "evidence_audit_issues": 0,
        }
        for name in ("oracle", "rules")
    }
    rows = []
    for entry, source, annotation in pages:
        reference = validate_catalog(annotation["reference"])
        if audit_catalog(reference):
            raise ValueError("pilot reference fails evidence audit")
        command = tuple(entry["command_path"])
        predictions = {
            "oracle": assemble(
                source, command, [(label, 1.0) for label in annotation["labels"]], ParserEngine()
            ),
            "rules": parse_help(
                source["canonical_text"], command_path=command, engine=ParserEngine()
            ),
        }
        row = {
            "id": entry["id"],
            "canonical_sha256": source["canonical_sha256"],
            "reference_records": len(reference["flags"]),
            "reference_spellings": len(identities(reference)),
        }
        expected_groups = {frozenset(a["value"] for a in f["aliases"]) for f in reference["flags"]}
        for name, prediction in predictions.items():
            counts = flag_counts(prediction, reference)
            for key, value in counts.items():
                engines[name]["counts"][key] += value
            groups = {frozenset(a["value"] for a in f["aliases"]) for f in prediction["flags"]}
            issues = audit_catalog(prediction)
            engines[name]["flag_records"] += len(prediction["flags"])
            engines[name]["exact_alias_groups"] += len(groups & expected_groups)
            engines[name]["evidence_audit_issues"] += len(issues)
            expected = identities(reference)
            actual = identities(prediction)
            row[name] = {
                "counts": counts,
                "status": prediction["status"],
                "flag_records": len(prediction["flags"]),
                "exact_alias_groups": len(groups & expected_groups),
                "missed_spellings": sorted(spelling for _, spelling in expected - actual),
                "false_spellings": sorted(spelling for _, spelling in actual - expected),
                "diagnostics": prediction["diagnostics"],
                "evidence_audit_issues": issues,
            }
        rows.append(row)
    for result in engines.values():
        metrics = rates(result["counts"])
        metrics["accepted_spellings"] = metrics.pop("accepted")
        result["metrics"] = metrics
    return {
        "report_version": 1,
        "training_pilot_only": True,
        "release_qualified": False,
        "development_gate_evaluated": False,
        "pages": len(pages),
        "reference_records": sum(row["reference_records"] for row in rows),
        "reference_spellings": sum(row["reference_spellings"] for row in rows),
        "limitations": [
            "Training examples were used to fix the assembler; this is a regression diagnostic.",
            "No development/test track, calibrated model, confidence interval or release selection is evaluated.",
        ],
        **engines,
        "per_page": rows,
    }


def main(argv=None):
    """Run an explicit validation or research operation on authorized inputs."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "operation",
        choices=[
            "validate",
            "pilot-diagnostic",
            "assembler-gate",
            "train-crf",
            "train-neural",
            "final",
        ],
    )
    parser.add_argument("--manifest", type=Path, help="path to the capture manifest")
    parser.add_argument("--output", default="artifacts/crf.model")
    parser.add_argument("--output-dir")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--no-cnn", action="store_true", help="train the feature-only ablation")
    args = parser.parse_args(argv)
    try:
        if args.resume and args.operation != "train-neural":
            raise ValueError("--resume is only supported by train-neural")
        if args.no_cnn and args.operation != "train-neural":
            raise ValueError("--no-cnn is only supported by train-neural")
        if args.operation == "final":
            raise ValueError(
                "Final evaluation requires a frozen manifest, calibrated policy, and selected engine"
            )
        if args.manifest is None:
            parser.error("--manifest is required for " + args.operation)
        manifest_bytes = args.manifest.read_bytes()
        manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        data, pages = load_manifest(
            args.manifest,
            splits=("train",) if args.operation == "pilot-diagnostic" else ("train", "dev"),
            manifest_bytes=manifest_bytes,
        )
        if args.operation == "pilot-diagnostic":
            report = pilot_diagnostic(pages)
            report["manifest_sha256"] = manifest_sha256
            root = Path(__file__).parent
            report["code_sha256"] = {
                name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                for name in ("core.py", "parser.py", "audit.py", "experiment.py")
            }
            try:
                report["base_revision"] = subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
                ).strip()
                report["working_tree_dirty"] = bool(
                    subprocess.check_output(["git", "status", "--porcelain"], text=True)
                )
            except (OSError, subprocess.SubprocessError):
                report["base_revision"] = None
                report["working_tree_dirty"] = None
            print(json.dumps(report, indent=2))
            return 0
        if args.operation == "validate":
            print(
                json.dumps(
                    {
                        "entries": len(data["entries"]),
                        "training_pages": sum(entry["split"] == "train" for entry, _, _ in pages),
                        "development_pages": sum(entry["split"] == "dev" for entry, _, _ in pages),
                    }
                )
            )
            return 0
        dev = [p for p in pages if p[0]["split"] == "dev"]
        gate = assembler_gate(dev)
        if args.operation == "assembler-gate":
            print(json.dumps(gate, indent=2))
            return 0 if gate["passed"] else 1
        require_full_corpus(data)
        if not gate["passed"]:
            raise ValueError("assembler gate has not passed")
        if args.operation == "train-neural":
            from .training import (
                CHECKPOINT_SECONDS,
                GRADIENT_CLIP,
                LEARNING_RATE,
                THREADS,
                TRAIN_SEEDS,
                TRAIN_SECONDS,
                WINDOW_BATCH_SIZE,
                WINDOW_OVERLAP,
                WINDOW_SIZE,
                run_neural_overfit_gate,
                train_neural_seed,
            )

            try:
                dirty = subprocess.check_output(
                    [
                        "git",
                        "status",
                        "--porcelain",
                        "--",
                        "src/helpcat",
                        "tests",
                        "pyproject.toml",
                        "uv.lock",
                        "docs/SPEC.md",
                        "docs/PREREGISTRATION.md",
                    ],
                    text=True,
                )
                revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("training requires git revision metadata") from exc
            if dirty:
                raise ValueError(
                    "commit source, tests, protocol, and dependency files before training"
                )
            if not revision:
                raise ValueError("could not identify the training code revision")
            default_output = "artifacts/neural-no-cnn" if args.no_cnn else "artifacts/neural"
            output_dir = Path(args.output_dir or default_output)
            training_pages = [
                (source["canonical_text"], annotation["labels"])
                for entry, source, annotation in pages
                if entry["split"] == "train"
            ]
            training_ids = [entry["id"] for entry, _, _ in pages if entry["split"] == "train"]
            development_pages = [
                (source["canonical_text"], annotation["labels"])
                for entry, source, annotation in pages
                if entry["split"] == "dev"
            ]
            overfit = run_neural_overfit_gate(
                training_pages[:8],
                output_dir,
                code_revision=revision,
                page_ids=training_ids[:8],
            )
            print(json.dumps({"event": "overfit_gate", **overfit}), flush=True)
            if not overfit["passed"]:
                raise ValueError("neural overfit gate did not reach 99.5% line accuracy")
            seed_results = [
                train_neural_seed(
                    training_pages,
                    development_pages,
                    output_dir,
                    seed=seed,
                    code_revision=revision,
                    budget_seconds=TRAIN_SECONDS,
                    checkpoint_seconds=CHECKPOINT_SECONDS,
                    threads=THREADS,
                    resume=args.resume,
                    use_cnn=not args.no_cnn,
                )
                for seed in TRAIN_SEEDS
            ]
            result = {
                "experiment_version": 1,
                "manifest": args.manifest,
                "manifest_sha256": manifest_sha256,
                "code_revision": revision,
                "assembler_gate": gate,
                "overfit_gate": overfit,
                "checkpoint_selection": {
                    "primary": "development macro-F1 over observed labels",
                    "tie_breaker": "development cross-entropy",
                },
                "protocol": {
                    "seeds": list(TRAIN_SEEDS),
                    "seconds_per_seed": TRAIN_SECONDS,
                    "checkpoint_seconds": CHECKPOINT_SECONDS,
                    "cpu_threads": THREADS,
                    "window_lines": WINDOW_SIZE,
                    "window_overlap": WINDOW_OVERLAP,
                    "window_batch_size": WINDOW_BATCH_SIZE,
                    "architecture": "features-bigru-1" if args.no_cnn else "charcnn-bigru-1",
                    "optimizer": "AdamW",
                    "learning_rate": LEARNING_RATE,
                    "gradient_clip": GRADIENT_CLIP,
                },
                "seeds": seed_results,
            }
            output_dir.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(dir=output_dir)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(result, stream, indent=2)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, output_dir / "results.json")
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            print(json.dumps(result, indent=2))
            return 0
        from .crf import train_crf

        train = [
            (source["canonical_text"].split("\n"), ann["labels"])
            for entry, source, ann in pages
            if entry["split"] == "train"
        ]
        train_crf(train, Path(args.output))
        return 0
    except (OSError, ValueError, KeyError) as exc:
        print(f"helpcat experiment: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
