"""Sweep engine score cutoffs against dev catalog correctness only."""

import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from evaluate_dev import load_tagger, sha256

from helpcat.calibration import evaluate_thresholds, select_operating_point
from helpcat.corpus import load_manifest
from helpcat.hybrid import RulesOptionBackstop


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--engine", choices=("rules", "crf", "neural"), default="neural")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cache-dir", type=Path)
    parser.add_argument("--rules-option-backstop", action="store_true")
    args = parser.parse_args(argv)
    if args.engine == "rules" and args.model is not None:
        parser.error("--model is not used with the rules engine")
    if args.engine != "rules" and args.model is None:
        parser.error("--model is required for CRF and neural engines")
    if args.engine != "neural" and (args.cache_dir is not None or args.rules_option_backstop):
        parser.error("--cache-dir and --rules-option-backstop require the neural engine")

    manifest_bytes = args.manifest.read_bytes()
    _, pages = load_manifest(args.manifest, splits=("dev",), manifest_bytes=manifest_bytes)
    if not pages:
        raise ValueError("development split is empty")
    tagger = load_tagger(args.engine, args.model, cache_dir=args.cache_dir)
    if args.rules_option_backstop:
        tagger = RulesOptionBackstop(tagger)
    predictions = [tagger.predict(source["canonical_text"].split("\n")) for _, source, _ in pages]
    results = evaluate_thresholds(pages, predictions, version=tagger.name + "-threshold-sweep")
    selected = select_operating_point(results)
    candidate_spellings = max(row["accepted_option_spellings"] for row in results)
    result = {
        "experiment_version": 1,
        "evaluation_split": "dev",
        "development_only": True,
        "selection_bias_warning": (
            "Threshold selection uses development data. Neural checkpoint selection also uses this split."
        ),
        "engine": tagger.name,
        "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "model_sha256": sha256(args.model) if args.model is not None else None,
        "minimum_precision": 0.99,
        "minimum_accepted_flag_records": 500,
        "selected_operating_point": selected,
        "eligible_operating_point_found": selected is not None,
        "risk_coverage_definition": (
            "Coverage is accepted option spellings divided by the spellings assembled at threshold 0. "
            "Risk is 1 minus exact-spelling precision among accepted spellings."
        ),
        "risk_coverage": [
            {
                "threshold": row["threshold"],
                "accepted_option_spellings": row["accepted_option_spellings"],
                "candidate_option_spellings": candidate_spellings,
                "coverage": row["accepted_option_spellings"] / candidate_spellings
                if candidate_spellings
                else None,
                "risk": 1 - row["precision"] if row["precision"] is not None else None,
                "false_positive_spellings": row["fp"],
            }
            for row in results
        ],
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
