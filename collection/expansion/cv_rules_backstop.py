"""Nested project/leakage-group CV for neural option backstop research."""

import argparse
import hashlib
import json
import random
import subprocess
from pathlib import Path

from helpcat.audit import audit_catalog
from helpcat.corpus import load_manifest
from helpcat.hybrid import RulesOptionBackstop
from helpcat.parser import ParserEngine, assemble
from helpcat.training import train_neural_seed


def connected_groups(entries):
    """Keep pages together when either project or leakage-group identity matches."""
    parent = {}

    def find(node):
        parent.setdefault(node, node)
        if parent[node] != node:
            parent[node] = find(parent[node])
        return parent[node]

    def union(left, right):
        a, b = find(left), find(right)
        if a != b:
            parent[max(a, b)] = min(a, b)

    for entry in entries:
        project = ("project", entry["project"])
        leakage = ("leakage", entry["leakage_group"])
        union(project, leakage)
    groups = {}
    for entry in entries:
        root = find(("project", entry["project"]))
        groups.setdefault(root, []).append(entry["id"])
    return {key: sorted(set(ids)) for key, ids in groups.items()}


def balanced_bins(groups, count, seed):
    """Deterministically distribute whole connected groups by page count."""
    rng = random.Random(seed)
    ordered = [(key, sorted(ids), rng.random()) for key, ids in groups.items()]
    ordered.sort(key=lambda item: (-len(item[1]), item[2], item[0]))
    bins = [[] for _ in range(count)]
    sizes = [0] * count
    for key, ids, _ in ordered:
        index = min(range(count), key=lambda i: (sizes[i], i))
        bins[index].append(key)
        sizes[index] += len(ids)
    return bins


def nested_folds(groups, *, fold_count=3, seed=20261124):
    """Return disjoint outer test and inner validation group sets."""
    outer = balanced_bins(groups, fold_count, seed)
    folds = []
    for index, heldout in enumerate(outer):
        remaining = {key: ids for key, ids in groups.items() if key not in heldout}
        inner = balanced_bins(remaining, 5, seed + index + 1)
        validation = set(inner[0])
        training = set(remaining) - validation
        folds.append((set(heldout), validation, training))
    return folds


def evaluate(pages, tagger):
    per_project = {}
    totals = {key: 0 for key in ("tp", "fp", "fn")}
    accepted_records = audit_issues = 0
    engine = ParserEngine(tagger=tagger, threshold=0.0, version=tagger.name + "-cv")
    for entry, source, annotation in pages:
        predictions = tagger.predict(source["canonical_text"].split("\n"))
        catalog = assemble(source, tuple(entry["command_path"]), predictions, engine)
        expected = {
            (tuple(annotation["reference"]["command_path"]), alias["value"])
            for record in annotation["reference"]["flags"]
            for alias in record["aliases"]
        }
        actual = {
            (tuple(catalog["command_path"]), alias["value"])
            for record in catalog["flags"]
            for alias in record["aliases"]
        }
        counts = {
            "tp": len(expected & actual),
            "fp": len(actual - expected),
            "fn": len(expected - actual),
        }
        project = per_project.setdefault(entry["project"], {key: 0 for key in totals})
        for key, value in counts.items():
            totals[key] += value
            project[key] += value
        accepted_records += len(catalog["flags"])
        audit_issues += len(audit_catalog(catalog))
    macro_precision, macro_recall = [], []
    for counts in per_project.values():
        macro_precision.append(
            counts["tp"] / (counts["tp"] + counts["fp"]) if counts["tp"] + counts["fp"] else 0.0
        )
        macro_recall.append(
            counts["tp"] / (counts["tp"] + counts["fn"]) if counts["tp"] + counts["fn"] else 0.0
        )
    return {
        **totals,
        "precision": totals["tp"] / (totals["tp"] + totals["fp"])
        if totals["tp"] + totals["fp"]
        else None,
        "recall": totals["tp"] / (totals["tp"] + totals["fn"])
        if totals["tp"] + totals["fn"]
        else 0.0,
        "project_macro_precision": sum(macro_precision) / len(macro_precision),
        "project_macro_recall": sum(macro_recall) / len(macro_recall),
        "accepted_flag_records": accepted_records,
        "evidence_audit_issues": audit_issues,
        "projects": len(per_project),
        "pages": len(pages),
    }


def code_revision():
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    paths = [
        "src/helpcat",
        "tests",
        "collection/expansion/cv_rules_backstop.py",
        "docs/SPEC.md",
        "docs/PREREGISTRATION.md",
        "pyproject.toml",
        "uv.lock",
    ]
    status = subprocess.check_output(["git", "status", "--porcelain", "--", *paths], text=True)
    if status:
        raise ValueError("commit training code, tests, protocol, and dependencies before CV")
    return revision


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--budget-seconds", type=int, default=600)
    parser.add_argument("--threads", type=int, default=2)
    parser.add_argument("--seed", type=int, default=17, choices=(17, 29, 43))
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if args.budget_seconds < 1 or args.threads < 1:
        raise ValueError("budget and thread count must be positive")

    revision = code_revision()
    manifest_bytes = args.manifest.read_bytes()
    _, loaded = load_manifest(args.manifest, splits=("train",), manifest_bytes=manifest_bytes)
    pages = {entry["id"]: (entry, source, annotation) for entry, source, annotation in loaded}
    entries = [entry for entry, _, _ in loaded]
    groups = connected_groups(entries)
    folds = nested_folds(groups)
    manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()
    results = []

    for index, (heldout, validation, training) in enumerate(folds):
        fold_dir = args.output_dir / f"fold-{index}"
        fold_dir.mkdir(parents=True, exist_ok=True)
        result_path = fold_dir / "result.json"
        if result_path.exists():
            previous = json.loads(result_path.read_text())
            if (
                previous.get("manifest_sha256") != manifest_hash
                or previous.get("code_revision") != revision
                or previous.get("seed") != args.seed
                or previous.get("budget_seconds") != args.budget_seconds
                or previous.get("threads") != args.threads
            ):
                raise ValueError(
                    f"existing fold {index} uses different inputs; choose a new output"
                )
            results.append(previous)
            continue
        train_ids = {page_id for group in training for page_id in groups[group]}
        validation_ids = {page_id for group in validation for page_id in groups[group]}
        heldout_ids = {page_id for group in heldout for page_id in groups[group]}
        if train_ids & validation_ids or train_ids & heldout_ids or validation_ids & heldout_ids:
            raise ValueError("nested fold groups overlap")
        train_pages = [
            (pages[page_id][1]["canonical_text"], pages[page_id][2]["labels"])
            for page_id in sorted(train_ids)
        ]
        validation_pages = [
            (pages[page_id][1]["canonical_text"], pages[page_id][2]["labels"])
            for page_id in sorted(validation_ids)
        ]
        outer_pages = [pages[page_id] for page_id in sorted(heldout_ids)]
        print(
            f"fold {index}: train={len(train_ids)} inner_dev={len(validation_ids)} "
            f"outer={len(heldout_ids)} groups={len(heldout)}",
            flush=True,
        )
        trained = train_neural_seed(
            train_pages,
            validation_pages,
            fold_dir,
            seed=args.seed,
            code_revision=revision,
            budget_seconds=args.budget_seconds,
            checkpoint_seconds=min(300, args.budget_seconds),
            threads=args.threads,
            resume=args.resume,
        )
        import torch

        from helpcat.neural import LineModel, NeuralTagger
        from helpcat.training import restore_checkpoint

        model_path = fold_dir / f"seed-{args.seed}-best.pt"
        payload = torch.load(model_path, map_location="cpu", weights_only=True)
        model = LineModel(use_cnn=payload["model_config"]["use_cnn"])
        restore_checkpoint(model_path, model, expected_revision=revision)
        neural = NeuralTagger(model, cache=fold_dir / "features", threads=args.threads)
        hybrid = RulesOptionBackstop(neural)
        result = {
            "fold": index,
            "seed": args.seed,
            "budget_seconds": args.budget_seconds,
            "threads": args.threads,
            "code_revision": revision,
            "manifest_sha256": manifest_hash,
            "outer_groups": sorted(heldout),
            "outer_capture_ids": sorted(heldout_ids),
            "inner_validation_groups": sorted(validation),
            "training": trained,
            "neural": evaluate(outer_pages, neural),
            "hybrid": evaluate(outer_pages, hybrid),
        }
        result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        results.append(result)
        print(
            json.dumps({"fold": index, "neural": result["neural"], "hybrid": result["hybrid"]}),
            flush=True,
        )

    summary = {
        "experiment_version": 1,
        "evaluation_split": "nested grouped cross-validation within train only",
        "manifest_sha256": manifest_hash,
        "code_revision": revision,
        "seed": args.seed,
        "budget_seconds_per_fold": args.budget_seconds,
        "threads": args.threads,
        "fold_count": len(folds),
        "heldout_payloads_opened": False,
        "folds": results,
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
