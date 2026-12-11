"""Save, validate, and restore CPU model checkpoints.

A failed write keeps the old file. Loading checks data before changing model state."""

import os
from pathlib import Path
import math
import random
import pickle
import tempfile
import zipfile
import torch
from .core import LABELS
from .features import FEATURE_CONFIG


def save_checkpoint(path, model, optimizer, session):
    """Save model, optimizer, and random state with an atomic replacement.

    Keep the previous checkpoint until the new file is written and synced."""
    required = {"seed", "step", "elapsed_seconds", "code_revision"}
    if not required <= session.keys():
        raise ValueError("checkpoint session is incomplete")
    payload = {
        "version": 1,
        "model_config": model.config,
        "feature_config": FEATURE_CONFIG,
        "labels": list(LABELS),
        "model": model.state_dict(),
        "optimizer": optimizer.state_dict(),
        "session": dict(session),
        "python_rng": random.getstate(),
        "torch_rng": torch.get_rng_state(),
        "torch_version": str(torch.__version__),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            torch.save(payload, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_checkpoint_payload(payload):
    """Check a safe-loaded checkpoint before it controls a model or run."""
    required = {
        "version",
        "model_config",
        "feature_config",
        "labels",
        "model",
        "optimizer",
        "session",
        "python_rng",
        "torch_rng",
        "torch_version",
    }
    if not isinstance(payload, dict) or not required <= payload.keys():
        raise ValueError("checkpoint is missing required fields")
    if type(payload["version"]) is not int or payload["version"] != 1:
        raise ValueError("checkpoint version is unsupported")
    config = payload["model_config"]
    expected_keys = {"architecture", "use_cnn", "hidden_size", "layers", "byte_width"}
    if (
        not isinstance(config, dict)
        or set(config) != expected_keys
        or config.get("architecture") != "charcnn-bigru-1"
        or type(config.get("use_cnn")) is not bool
        or config.get("hidden_size") != 128
        or config.get("layers") != 2
        or config.get("byte_width") != 48
    ):
        raise ValueError("checkpoint model configuration is invalid")
    if payload["feature_config"] != FEATURE_CONFIG:
        raise ValueError("checkpoint feature configuration mismatch")
    if payload["labels"] != list(LABELS):
        raise ValueError("checkpoint label vocabulary mismatch")
    if not isinstance(payload["model"], dict) or any(
        not isinstance(value, torch.Tensor) for value in payload["model"].values()
    ):
        raise ValueError("checkpoint model state is invalid")
    optimizer = payload["optimizer"]
    if (
        not isinstance(optimizer, dict)
        or not isinstance(optimizer.get("state"), dict)
        or not isinstance(optimizer.get("param_groups"), list)
    ):
        raise ValueError("checkpoint optimizer state is invalid")
    session = payload["session"]
    session_fields = {"seed", "step", "elapsed_seconds", "code_revision"}
    if not isinstance(session, dict) or not session_fields <= session.keys():
        raise ValueError("checkpoint session is incomplete")
    if (
        type(session["seed"]) is not int
        or type(session["step"]) is not int
        or isinstance(session["elapsed_seconds"], bool)
        or not isinstance(session["elapsed_seconds"], (int, float))
        or not math.isfinite(session["elapsed_seconds"])
        or session["elapsed_seconds"] < 0
        or not isinstance(session["code_revision"], str)
    ):
        raise ValueError("checkpoint session values are invalid")
    if not isinstance(payload["python_rng"], tuple) or not isinstance(
        payload["torch_rng"], torch.Tensor
    ):
        raise ValueError("checkpoint random state is invalid")
    if payload["torch_rng"].dtype != torch.uint8 or payload["torch_rng"].ndim != 1:
        raise ValueError("checkpoint Torch random state is invalid")
    if not isinstance(payload["torch_version"], str):
        raise ValueError("checkpoint Torch version is invalid")
    return payload


def load_checkpoint(path):
    """Load tensor-only checkpoint data and report malformed files clearly."""
    try:
        payload = torch.load(path, map_location="cpu", weights_only=True)
    except (
        OSError,
        EOFError,
        RuntimeError,
        ValueError,
        TypeError,
        pickle.UnpicklingError,
        zipfile.BadZipFile,
    ) as exc:
        raise ValueError(f"invalid neural checkpoint: {exc}") from exc
    return validate_checkpoint_payload(payload)


def restore_checkpoint(path, model, optimizer=None, *, expected_revision=None, payload=None):
    """Check the checkpoint, then load weights and optional training state.

    If optimizer or random-state loading fails, the model may already have
    changed. Discard those objects and retry with fresh ones."""
    payload = load_checkpoint(path) if payload is None else validate_checkpoint_payload(payload)
    if (
        payload["model_config"] != model.config
        or payload["feature_config"] != FEATURE_CONFIG
        or payload["labels"] != list(LABELS)
        or payload["torch_version"] != str(torch.__version__)
    ):
        raise ValueError("checkpoint configuration mismatch")
    if expected_revision is not None and payload["session"]["code_revision"] != expected_revision:
        raise ValueError("checkpoint code revision mismatch")
    expected_state = model.state_dict()
    stored_state = payload["model"]
    if set(stored_state) != set(expected_state) or any(
        stored_state[name].shape != expected_state[name].shape for name in expected_state
    ):
        raise ValueError("checkpoint model weights do not match the selected architecture")
    model.load_state_dict(stored_state)
    if optimizer is not None:
        try:
            optimizer.load_state_dict(payload["optimizer"])
            random.setstate(payload["python_rng"])
            torch.set_rng_state(payload["torch_rng"])
        except (KeyError, RuntimeError, TypeError, ValueError) as exc:
            raise ValueError(f"checkpoint training state is invalid: {exc}") from exc
    return payload["session"]
