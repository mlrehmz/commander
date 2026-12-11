"""Lazy tagger loading; runtime rules need no training libraries."""

import json
import math
from pathlib import Path

from .parser import ParserEngine, RulesTagger


def _load_policy(path, name):
    if path is None:
        if name != "rules":
            raise ValueError("learned engines require a record-selection policy")
        return {}

    policy_path = Path(path)
    if policy_path.stat().st_size > 1024 * 1024:
        raise ValueError("policy exceeds 1 MiB limit")
    try:
        with policy_path.open("rb") as stream:
            raw = stream.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError("policy exceeds 1 MiB limit")
        config = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid policy JSON: {exc}") from exc
    if not isinstance(config, dict):
        raise ValueError("policy must be a JSON object")
    allowed = {"engine", "version", "threshold", "calibrated", "experimental"}
    if set(config) - allowed:
        raise ValueError("policy contains unsupported fields")
    if config.get("engine", name) != name:
        raise ValueError("policy engine mismatch")
    version = config.get("version", "rules-2" if name == "rules" else f"{name}-1")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("policy version must be a nonempty string")
    threshold = config.get("threshold", 0.0)
    if (
        isinstance(threshold, bool)
        or not isinstance(threshold, (int, float))
        or not math.isfinite(threshold)
        or not 0 <= threshold <= 1
    ):
        raise ValueError("policy threshold must be a number in [0,1]")
    for key in ("calibrated", "experimental"):
        if key in config and not isinstance(config[key], bool):
            raise ValueError(f"policy {key} field must be boolean")
    if config.get("calibrated", False):
        raise ValueError(
            "calibrated policy artifacts are not yet supported; use experimental policy"
        )
    return config


def load_engine(name="rules", *, model=None, policy=None, cache=None):
    """Build the selected tagger after checking its model and policy.

    The rules engine does not import Torch or the research libraries.
    Learned engines need explicit model and experimental policy inputs."""
    if name not in ("rules", "crf", "neural"):
        raise ValueError(f"unknown engine: {name}")
    if cache is not None and name != "neural":
        raise ValueError("feature cache is only supported by the neural engine")
    config = _load_policy(policy, name)
    if name == "rules":
        tagger = RulesTagger()
    elif name == "crf":
        from .crf import CRFTagger

        if model is None:
            raise ValueError("CRF requires --model")
        tagger = CRFTagger(model)
    elif name == "neural":
        if model is None:
            raise ValueError("neural engine requires --model")
        from .neural import LineModel, NeuralTagger
        from .checkpoints import load_checkpoint, restore_checkpoint

        payload = load_checkpoint(model)
        network = LineModel(use_cnn=payload["model_config"]["use_cnn"])
        restore_checkpoint(model, network, payload=payload)
        tagger = NeuralTagger(network, cache=cache)
    version = config.get("version", "rules-2" if name == "rules" else f"{name}-1")
    return ParserEngine(
        tagger=tagger,
        threshold=config.get("threshold", 0.0),
        version=version,
        calibrated=False,
    )
