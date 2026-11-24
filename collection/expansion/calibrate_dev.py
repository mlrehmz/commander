"""Sweep learned-engine score cutoffs against dev catalog correctness only."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from helpcat.calibration import evaluate_thresholds, select_operating_point
from helpcat.corpus import load_manifest
from helpcat.hybrid import RulesOptionBackstop


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_neural(model_path, cache_dir=None):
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
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--rules-option-backstop", action="store_true")
    args = parser.parse_args(argv)

    manifest_bytes = args.manifest.read_bytes()
    _, pages = load_manifest(args.manifest, splits=("dev",), manifest_bytes=manifest_bytes)
    if not pages:
        raise ValueError("development split is empty")
    tagger = load_neural(args.model, args.cache_dir)
    if args.rules_option_backstop:
        tagger = RulesOptionBackstop(tagger)
    predictions = [tagger.predict(source["canonical_text"].split("\n")) for _, source, _ in pages]
    results = evaluate_thresholds(pages, predictions, version=tagger.name + "-threshold-sweep")
    selected = select_operating_point(results)
    result = {
        "experiment_version": 1,
        "evaluation_split": "dev",
        "development_only": True,
        "selection_bias_warning": (
            "Neural checkpoints were selected using dev; this sweep is exploratory and is not an independent estimate."
        ),
        "engine": tagger.name,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "model_sha256": sha256(args.model),
        "minimum_precision": 0.99,
        "minimum_accepted_flag_records": 500,
        "selected_operating_point": selected,
        "eligible_operating_point_found": selected is not None,
        "thresholds": results,
    }
    try:
        result["evaluator_revision"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.SubprocessError):
        result["evaluator_revision"] = None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "engine",
                    "eligible_operating_point_found",
                    "selected_operating_point",
                    "evaluator_revision",
                )
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
