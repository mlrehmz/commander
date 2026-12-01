"""Atomic resumable CPU checkpoints. Research runs are gated by the CLI."""

import os
from pathlib import Path
import hashlib
import json
import math
import random
import pickle
import tempfile
import time
import zipfile

import torch

from .core import LABELS
from .features import (
    FEATURE_CONFIG,
    WINDOW_OVERLAP,
    WINDOW_SIZE,
    FeatureCache,
    windows,
)
from .neural import WINDOW_BATCH_SIZE

TRAIN_SEEDS = (17, 29, 43)
TRAIN_SECONDS = 90 * 60
CHECKPOINT_SECONDS = 10 * 60
THREADS = 2
LEARNING_RATE = 1e-3
GRADIENT_CLIP = 1.0


def _prepare_pages(pages, cache):
    label_ids = {label: index for index, label in enumerate(LABELS)}
    prepared = []
    for text, labels in pages:
        lines = text.split("\n")
        if len(lines) != len(labels) or any(label not in label_ids for label in labels):
            raise ValueError("training labels do not align with source lines")
        features = cache.get(text)
        chunks = []
        for start, end in windows(len(lines), size=WINDOW_SIZE, overlap=WINDOW_OVERLAP):
            chunks.append(
                {
                    "start": start,
                    "end": end,
                    "bytes": features["bytes"][start:end],
                    "numeric": features["numeric"][start:end],
                    "labels": [label_ids[label] for label in labels[start:end]],
                }
            )
        prepared.append((labels, chunks))
    if not prepared:
        raise ValueError("training and development pages are required")
    return prepared


def _dataset_digest(train_pages, dev_pages):
    digest = hashlib.sha256()
    for split, pages in (("train", train_pages), ("dev", dev_pages)):
        digest.update(split.encode())
        for text, labels in pages:
            digest.update(hashlib.sha256(text.encode()).digest())
            digest.update(json.dumps(labels, separators=(",", ":")).encode())
    return digest.hexdigest()


def _evaluate(model, pages, *, deadline=None):
    import torch

    from .neural import tensor_batch
    from .features import merge_predictions

    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("development evaluation reached the run deadline")
    model.eval()
    page_predictions = [[] for _ in pages]
    batches = []
    for page_index, (_, chunks) in enumerate(pages):
        for chunk in chunks:
            batches.append((page_index, chunk))

    with torch.inference_mode():
        for offset in range(0, len(batches), WINDOW_BATCH_SIZE):
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("development evaluation reached the run deadline")
            batch = batches[offset : offset + WINDOW_BATCH_SIZE]
            inputs = tensor_batch([chunk for _, chunk in batch])
            probabilities = model(*inputs).softmax(dim=-1)
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("development evaluation reached the run deadline")
            for row, (page_index, chunk) in enumerate(batch):
                length = chunk["end"] - chunk["start"]
                page_predictions[page_index].append(
                    (
                        chunk["start"],
                        probabilities[row, :length].cpu().tolist(),
                    )
                )

    gold, predicted = [], []
    total_loss = 0.0
    for (labels, _), candidates in zip(pages, page_predictions):
        merged = merge_predictions(len(labels), candidates)
        label_ids = [LABELS.index(label) for label in labels]
        for target, distribution in zip(label_ids, merged):
            total_loss -= math.log(max(distribution[target], 1e-12))
        gold.extend(label_ids)
        predicted.extend(max(range(len(LABELS)), key=lambda index: row[index]) for row in merged)

    observed = set(gold) | set(predicted)
    f1_scores = []
    for label in sorted(observed):
        true_positive = sum(a == label and b == label for a, b in zip(gold, predicted))
        false_positive = sum(a != label and b == label for a, b in zip(gold, predicted))
        false_negative = sum(a == label and b != label for a, b in zip(gold, predicted))
        denominator = 2 * true_positive + false_positive + false_negative
        f1_scores.append(2 * true_positive / denominator if denominator else 0.0)
    accuracy = sum(a == b for a, b in zip(gold, predicted)) / len(gold)
    return {
        "macro_f1": sum(f1_scores) / len(f1_scores),
        "accuracy": accuracy,
        "cross_entropy": total_loss / len(gold),
        "lines": len(gold),
    }


def _training_loss(model, optimizer, records):
    import torch
    from torch.nn import functional as F

    from .neural import tensor_batch

    inputs = tensor_batch(records)
    lengths = inputs[2]
    targets = torch.full((len(records), int(lengths.max())), -100, dtype=torch.long)
    for index, record in enumerate(records):
        targets[index, : len(record["labels"])] = torch.tensor(record["labels"])
    model.train()
    optimizer.zero_grad(set_to_none=True)
    logits = model(*inputs)
    loss = F.cross_entropy(logits.reshape(-1, len(LABELS)), targets.reshape(-1), ignore_index=-100)
    loss.backward()
    torch.nn.utils.clip_grad_norm_(model.parameters(), GRADIENT_CLIP)
    optimizer.step()
    return float(loss.detach())


def _next_checkpoint_after(elapsed_seconds, checkpoint_seconds):
    """Return the next checkpoint boundary after the time already elapsed."""
    return (int(elapsed_seconds // checkpoint_seconds) + 1) * checkpoint_seconds


def run_neural_overfit_gate(
    pages,
    output_dir,
    *,
    code_revision,
    page_ids=None,
    budget_seconds=10 * 60,
    threads=THREADS,
    max_steps=None,
):
    """Check that one seeded model can memorize eight training pages."""
    import torch

    from .collect import atomic_write
    from .neural import LineModel

    if len(pages) != 8:
        raise ValueError("the neural overfit gate requires exactly eight training pages")
    if budget_seconds <= 0 or threads < 1 or (max_steps is not None and max_steps < 1):
        raise ValueError("overfit gate limits must be positive")
    page_ids = list(page_ids or [str(index) for index in range(len(pages))])
    if len(page_ids) != len(pages):
        raise ValueError("page ids must match training pages")
    dataset_sha256 = _dataset_digest(pages, [])
    config = {
        "gate": "neural-overfit-v1",
        "seed": TRAIN_SEEDS[0],
        "code_revision": code_revision,
        "dataset_sha256": dataset_sha256,
        "page_ids": page_ids,
        "budget_seconds": budget_seconds,
        "threads": threads,
        "max_steps": max_steps,
        "window_size": WINDOW_SIZE,
        "window_overlap": WINDOW_OVERLAP,
        "window_batch_size": WINDOW_BATCH_SIZE,
        "optimizer": "AdamW",
        "learning_rate": LEARNING_RATE,
        "gradient_clip": GRADIENT_CLIP,
        "architecture": "charcnn-bigru-1",
    }
    report_path = Path(output_dir) / "overfit-gate.json"
    if report_path.exists():
        existing = json.loads(report_path.read_text())
        if any(existing.get(key) != value for key, value in config.items()):
            raise FileExistsError(
                "overfit report uses different inputs; choose a new output directory"
            )
        return existing

    cache = FeatureCache(Path(output_dir) / "overfit-features")
    prepared = _prepare_pages(pages, cache)
    records = [chunk for _, chunks in prepared for chunk in chunks]
    previous_python_rng = random.getstate()
    previous_torch_rng = torch.get_rng_state()
    previous_threads = torch.get_num_threads()
    previous_determinism = torch.are_deterministic_algorithms_enabled()
    random.seed(TRAIN_SEEDS[0])
    torch.manual_seed(TRAIN_SEEDS[0])
    torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(True)
    try:
        model = LineModel()
        optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE)
        started = time.monotonic()
        deadline = started + budget_seconds
        step = 0
        evaluated_step = None
        score = {"accuracy": 0.0, "macro_f1": 0.0, "cross_entropy": float("inf"), "lines": 0}
        evaluation_complete = True
        while time.monotonic() < deadline:
            order = list(range(len(records)))
            random.shuffle(order)
            for offset in range(0, len(order), WINDOW_BATCH_SIZE):
                _training_loss(
                    model,
                    optimizer,
                    [records[index] for index in order[offset : offset + WINDOW_BATCH_SIZE]],
                )
                step += 1
                if max_steps is not None and step >= max_steps:
                    break
                if time.monotonic() - started >= budget_seconds:
                    break
            try:
                score = _evaluate(model, prepared, deadline=deadline)
                evaluated_step = step
            except TimeoutError:
                evaluation_complete = False
                break
            if (
                score["accuracy"] >= 0.995
                or (max_steps is not None and step >= max_steps)
                or time.monotonic() - started >= budget_seconds
            ):
                break
        if evaluated_step != step and evaluation_complete:
            try:
                score = _evaluate(model, prepared, deadline=deadline)
                evaluated_step = step
            except TimeoutError:
                evaluation_complete = False
        elapsed = time.monotonic() - started
        report = {
            **config,
            "passed": evaluation_complete and score["accuracy"] >= 0.995,
            "steps": step,
            "evaluated_step": evaluated_step,
            "evaluation_complete": evaluation_complete,
            "elapsed_seconds": elapsed,
            "line_accuracy": score["accuracy"] if evaluation_complete else None,
            "macro_f1": score["macro_f1"] if evaluation_complete else None,
            "cross_entropy": score["cross_entropy"] if evaluation_complete else None,
            "line_count": score["lines"] if evaluation_complete else 0,
        }
        atomic_write(report_path, (json.dumps(report, indent=2) + "\n").encode())
        return report
    finally:
        random.setstate(previous_python_rng)
        torch.set_rng_state(previous_torch_rng)
        torch.use_deterministic_algorithms(previous_determinism)
        torch.set_num_threads(previous_threads)


def train_neural_seed(
    train_pages,
    dev_pages,
    output_dir,
    *,
    seed,
    code_revision,
    budget_seconds=TRAIN_SECONDS,
    checkpoint_seconds=CHECKPOINT_SECONDS,
    threads=THREADS,
    max_steps=None,
    resume=False,
    use_cnn=True,
):
    """Train one CPU seed and keep resumable and dev-best checkpoints."""
    import torch

    from .neural import LineModel

    if seed not in TRAIN_SEEDS:
        raise ValueError(f"seed must be one of {TRAIN_SEEDS}")
    if budget_seconds <= 0 or checkpoint_seconds <= 0 or threads < 1:
        raise ValueError("training budgets and thread count must be positive")
    if max_steps is not None and max_steps < 1:
        raise ValueError("max_steps must be positive")
    if not train_pages or not dev_pages:
        raise ValueError("training and development pages are required")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    latest_path = output_dir / f"seed-{seed}-latest.pt"
    best_path = output_dir / f"seed-{seed}-best.pt"
    resume_path = latest_path if latest_path.exists() else best_path
    if resume and not resume_path.exists():
        resume = False
    if not resume and (latest_path.exists() or best_path.exists()):
        raise FileExistsError("seed checkpoint exists; use resume or a new output directory")

    dataset_sha256 = _dataset_digest(train_pages, dev_pages)
    settings = {
        "seed": seed,
        "budget_seconds": budget_seconds,
        "checkpoint_seconds": checkpoint_seconds,
        "threads": threads,
        "max_steps": max_steps,
        "window_size": WINDOW_SIZE,
        "window_overlap": WINDOW_OVERLAP,
        "window_batch_size": WINDOW_BATCH_SIZE,
        "optimizer": "AdamW",
        "learning_rate": LEARNING_RATE,
        "gradient_clip": GRADIENT_CLIP,
        "architecture": "charcnn-bigru-1" if use_cnn else "features-bigru-1",
    }
    settings_sha256 = hashlib.sha256(
        json.dumps(settings, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    cache = FeatureCache(output_dir / "features")
    train = _prepare_pages(train_pages, cache)
    dev = _prepare_pages(dev_pages, cache)
    train_windows = [chunk for _, chunks in train for chunk in chunks]
    if not train_windows:
        raise ValueError("training pages contain no lines")

    previous_python_rng = random.getstate()
    previous_torch_rng = torch.get_rng_state()
    previous_threads = torch.get_num_threads()
    previous_determinism = torch.are_deterministic_algorithms_enabled()
    random.seed(seed)
    torch.manual_seed(seed)
    torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(True)
    try:
        model = LineModel(use_cnn=use_cnn)
        optimizer = torch.optim.AdamW(model.parameters(), lr=LEARNING_RATE)
        if resume:
            state = restore_checkpoint(
                resume_path, model, optimizer, expected_revision=code_revision
            )
            if state.get("seed") != seed or state.get("dataset_sha256") != dataset_sha256:
                raise ValueError("checkpoint seed or dataset mismatch")
            if state.get("settings_sha256") != settings_sha256:
                raise ValueError("checkpoint training settings mismatch")
            epoch = state["epoch"]
            order = state["order"]
            cursor = state["batch_cursor"]
            step = state["step"]
            elapsed_before = state["elapsed_seconds"]
            best_macro_f1 = state.get("best_macro_f1")
            best_cross_entropy = state.get("best_cross_entropy")
            best_step = state.get("best_step")
            if best_path.exists():
                best_model = LineModel(use_cnn=use_cnn)
                best_state = restore_checkpoint(
                    best_path, best_model, expected_revision=code_revision
                )
                if best_state.get("dataset_sha256") != dataset_sha256:
                    raise ValueError("best checkpoint dataset mismatch")
                if best_state.get("settings_sha256") != settings_sha256:
                    raise ValueError("best checkpoint training settings mismatch")
                best_macro_f1 = best_state["best_macro_f1"]
                best_cross_entropy = best_state["best_cross_entropy"]
                best_step = best_state["best_step"]
            else:
                best_macro_f1 = best_cross_entropy = best_step = None
            if order is not None and sorted(order) != list(range(len(train_windows))):
                raise ValueError("checkpoint window order mismatch")
            if not 0 <= cursor <= (len(order) if order is not None else 0):
                raise ValueError("checkpoint batch cursor mismatch")
        else:
            epoch = 0
            order = None
            cursor = 0
            step = 0
            elapsed_before = 0.0
            best_macro_f1 = best_cross_entropy = best_step = None

        started = time.monotonic()
        next_checkpoint = _next_checkpoint_after(elapsed_before, checkpoint_seconds)
        steps_this_run = 0

        def session(elapsed):
            return {
                "seed": seed,
                "step": step,
                "elapsed_seconds": elapsed,
                "code_revision": code_revision,
                "dataset_sha256": dataset_sha256,
                "settings_sha256": settings_sha256,
                "settings": settings,
                "epoch": epoch,
                "order": order,
                "batch_cursor": cursor,
                "best_macro_f1": best_macro_f1,
                "best_cross_entropy": best_cross_entropy,
                "best_step": best_step,
            }

        deadline = started + max(0.0, budget_seconds - elapsed_before)
        if best_macro_f1 is None:
            try:
                score = _evaluate(model, dev, deadline=deadline)
            except TimeoutError as exc:
                raise ValueError("seed budget is too short for development evaluation") from exc
            best_macro_f1 = score["macro_f1"]
            best_cross_entropy = score["cross_entropy"]
            best_step = step
            save_checkpoint(
                best_path, model, optimizer, session(elapsed_before + time.monotonic() - started)
            )

        while time.monotonic() < deadline:
            if max_steps is not None and steps_this_run >= max_steps:
                break
            if order is None:
                order = list(range(len(train_windows)))
                random.shuffle(order)
                cursor = 0
            if cursor >= len(order):
                order = None
                cursor = 0
                epoch += 1
                continue

            selected = order[cursor : cursor + WINDOW_BATCH_SIZE]
            _training_loss(model, optimizer, [train_windows[index] for index in selected])
            cursor += len(selected)
            step += 1
            steps_this_run += 1

            if cursor == len(order):
                epoch += 1
                order = None
                cursor = 0
                try:
                    score = _evaluate(model, dev, deadline=deadline)
                except TimeoutError:
                    break
                better = (
                    best_macro_f1 is None
                    or score["macro_f1"] > best_macro_f1
                    or (
                        score["macro_f1"] == best_macro_f1
                        and score["cross_entropy"] < best_cross_entropy
                    )
                )
                if better:
                    best_macro_f1 = score["macro_f1"]
                    best_cross_entropy = score["cross_entropy"]
                    best_step = step
                    save_checkpoint(
                        best_path,
                        model,
                        optimizer,
                        session(elapsed_before + time.monotonic() - started),
                    )

            elapsed = elapsed_before + time.monotonic() - started
            if elapsed >= next_checkpoint:
                save_checkpoint(latest_path, model, optimizer, session(elapsed))
                print(
                    json.dumps(
                        {
                            "event": "checkpoint",
                            "seed": seed,
                            "step": step,
                            "elapsed_seconds": elapsed,
                        }
                    ),
                    flush=True,
                )
                next_checkpoint += checkpoint_seconds

        elapsed = elapsed_before + time.monotonic() - started
        if best_path.exists():
            save_checkpoint(latest_path, model, optimizer, session(elapsed))
        else:
            raise ValueError("no development checkpoint was produced")
        return {
            "seed": seed,
            "step": step,
            "best_step": best_step,
            "best_macro_f1": best_macro_f1,
            "best_cross_entropy": best_cross_entropy,
            "elapsed_seconds": elapsed,
            "latest_checkpoint": str(latest_path),
            "best_checkpoint": str(best_path),
            "dataset_sha256": dataset_sha256,
        }
    finally:
        random.setstate(previous_python_rng)
        torch.set_rng_state(previous_torch_rng)
        torch.use_deterministic_algorithms(previous_determinism)
        torch.set_num_threads(previous_threads)


def save_checkpoint(path, model, optimizer, session):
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
