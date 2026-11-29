"""Evaluate a trained tagger on development data only; never opens test splits."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from helpcat.audit import audit_catalog
from helpcat.corpus import load_manifest
from helpcat.parser import ParserEngine, assemble


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def classification_metrics(gold, predicted):
    if len(gold) != len(predicted) or not gold:
        raise ValueError("gold and predicted labels must be nonempty and aligned")
    scores = []
    for label in sorted(set(gold) | set(predicted)):
        tp = sum(a == label and b == label for a, b in zip(gold, predicted))
        fp = sum(a != label and b == label for a, b in zip(gold, predicted))
        fn = sum(a == label and b != label for a, b in zip(gold, predicted))
        denom = 2 * tp + fp + fn
        scores.append(2 * tp / denom if denom else 0.0)
    return {
        "lines": len(gold),
        "accuracy": sum(a == b for a, b in zip(gold, predicted)) / len(gold),
        "macro_f1_observed_labels": sum(scores) / len(scores),
    }


def record_metrics(reference, prediction):
    expected = {
        (tuple(reference["command_path"]), alias["value"])
        for flag in reference["flags"]
        for alias in flag["aliases"]
    }
    actual = {
        (tuple(prediction["command_path"]), alias["value"])
        for flag in prediction["flags"]
        for alias in flag["aliases"]
    }
    tp, fp, fn = len(expected & actual), len(actual - expected), len(expected - actual)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "expected_spellings": len(expected),
        "predicted_spellings": len(actual),
    }


def load_tagger(name, model_path, *, cache_dir=None):
    if name == "rules":
        return ParserEngine().tagger
    if name == "crf":
        from helpcat.crf import CRFTagger

        return CRFTagger(model_path)
    import torch

    from helpcat.neural import LineModel, NeuralTagger
    from helpcat.training import restore_checkpoint

    payload = torch.load(model_path, map_location="cpu", weights_only=True)
    model = LineModel(use_cnn=payload["model_config"]["use_cnn"])
    restore_checkpoint(model_path, model)
    return NeuralTagger(model, cache=cache_dir)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--engine", choices=("crf", "neural"), required=True)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)

    manifest_bytes = args.manifest.read_bytes()
    _, pages = load_manifest(args.manifest, splits=("dev",), manifest_bytes=manifest_bytes)
    if not pages:
        raise ValueError("development split is empty")
    tagger = load_tagger(args.engine, args.model)
    engine = ParserEngine(tagger=tagger, threshold=0.0, version=f"{args.engine}-uncalibrated-1")
    rows = []
    all_gold, all_predicted = [], []
    total = {"tp": 0, "fp": 0, "fn": 0}
    audit_issues = 0
    for entry, source, annotation in pages:
        lines = source["canonical_text"].split("\n")
        predictions = tagger.predict(lines)
        predicted_labels = [label for label, _ in predictions]
        all_gold.extend(annotation["labels"])
        all_predicted.extend(predicted_labels)
        prediction = assemble(source, tuple(entry["command_path"]), predictions, engine)
        counts = record_metrics(annotation["reference"], prediction)
        for key in total:
            total[key] += counts[key]
        issues = audit_catalog(prediction)
        audit_issues += len(issues)
        rows.append({"id": entry["id"], **counts, "evidence_audit_issues": len(issues)})

    metrics = classification_metrics(all_gold, all_predicted)
    result = {
        "experiment_version": 1,
        "evaluation_split": "dev",
        "development_only": True,
        "threshold": 0.0,
        "threshold_calibrated": False,
        "selection_bias_warning": "Checkpoint selection also uses dev; these scores are not independent test estimates.",
        "engine": args.engine,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "model_sha256": sha256(args.model),
        "line_metrics": metrics,
        "record_metrics": {
            **total,
            "precision": total["tp"] / (total["tp"] + total["fp"])
            if total["tp"] + total["fp"]
            else None,
            "recall": total["tp"] / (total["tp"] + total["fn"])
            if total["tp"] + total["fn"]
            else None,
            "evidence_audit_issues": audit_issues,
            "project_macro_precision": sum(row["precision"] or 0 for row in rows) / len(rows),
            "project_macro_recall": sum(row["recall"] or 0 for row in rows) / len(rows),
        },
        "per_page": rows,
    }
    try:
        result["evaluator_revision"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.SubprocessError):
        result["evaluator_revision"] = None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
