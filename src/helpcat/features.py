"""Versioned line features; canonical source text is never truncated."""

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile

FEATURE_CONFIG = {
    "version": "features-1",
    "normalization_version": "1.0",
    "byte_width": 48,
    "tab_width": 8,
}
NUMERIC_WIDTH = 10
WINDOW_SIZE = 256
WINDOW_OVERLAP = 32


def windows(length, *, size=WINDOW_SIZE, overlap=WINDOW_OVERLAP):
    """Split lines into overlapping, bounded windows with their source offsets."""
    if length < 0 or not 0 <= overlap < size:
        raise ValueError("invalid window geometry")
    return [(start, min(length, start + size)) for start in range(0, length, size - overlap)]


def merge_predictions(length, predictions):
    """Choose each line's result from the window with the most context.

    On equal context, keep the earlier window's prediction."""
    chosen = [None] * length
    context = [-1] * length
    for start, rows in sorted(predictions, key=lambda p: p[0]):
        if start < 0 or start + len(rows) > length:
            raise ValueError("window outside page")
        for offset, row in enumerate(rows):
            score = min(offset, len(rows) - offset - 1)
            if score > context[start + offset]:
                chosen[start + offset], context[start + offset] = row, score
    if any(row is None for row in chosen):
        raise ValueError("window predictions do not cover page")
    return chosen


def payload_digest(features):
    """Hash feature values so a cache hit can be checked for corruption."""
    return hashlib.sha256(
        json.dumps(
            {key: features[key] for key in ("bytes", "numeric")},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _validate_config(config):
    if not isinstance(config, dict) or set(config) != set(FEATURE_CONFIG):
        raise ValueError("invalid feature configuration")
    if config["version"] != "features-1" or config["normalization_version"] != "1.0":
        raise ValueError("unsupported feature version")
    if (
        type(config["byte_width"]) is not int
        or not 1 <= config["byte_width"] <= 4096
        or type(config["tab_width"]) is not int
        or config["tab_width"] <= 0
    ):
        raise ValueError("invalid feature dimensions")
    return config


def _valid_feature_rows(features, expected_lines, config):
    byte_rows = features["bytes"]
    numeric_rows = features["numeric"]
    if not isinstance(byte_rows, list) or not isinstance(numeric_rows, list):
        return False
    if len(byte_rows) != expected_lines or len(numeric_rows) != expected_lines:
        return False
    for row in byte_rows:
        if not isinstance(row, list) or len(row) != config["byte_width"]:
            return False
        if any(type(value) is not int or not 0 <= value <= 256 for value in row):
            return False
    for row in numeric_rows:
        if not isinstance(row, list) or len(row) != NUMERIC_WIDTH:
            return False
        if any(type(value) is not float or not math.isfinite(value) for value in row):
            return False
    return True


def extract_features(text, config=None):
    """Build fixed-width byte inputs and numeric features from source lines.

    The parser still keeps the full source text for catalog evidence."""
    if config is None:
        config = dict(FEATURE_CONFIG)
    elif isinstance(config, dict):
        config = dict(config)
    else:
        raise ValueError("feature configuration must be an object")
    _validate_config(config)
    encoded = []
    numeric = []
    for line in text.split("\n"):
        raw = list(line.encode("utf-8")[: config["byte_width"]])
        encoded.append([b + 1 for b in raw] + [0] * (config["byte_width"] - len(raw)))
        expanded = line.expandtabs(config["tab_width"])
        stripped = line.strip()
        numeric.append(
            [
                math.log1p(len(expanded) - len(expanded.lstrip())) / 8,
                math.log1p(len(line)) / 8,
                float(not stripped),
                float(stripped.startswith("-")),
                float(stripped.endswith(":")),
                float(stripped.lower().startswith("usage:")),
                float(bool(re.search(r"\S {2,}\S", line))),
                float(bool(re.search(r"\b[A-Z][A-Z0-9_]+\b", line))),
                float("[" in line or "<" in line),
                float("\t" in line),
            ]
        )
    digest = hashlib.sha256(text.encode()).hexdigest()
    key = hashlib.sha256(
        json.dumps({"source": digest, "config": config}, sort_keys=True).encode()
    ).hexdigest()
    result = {
        "key": key,
        "source_sha256": digest,
        "config": config,
        "bytes": encoded,
        "numeric": numeric,
    }
    result["payload_sha256"] = payload_digest(result)
    return result


class FeatureCache:
    """Own reusable features keyed by canonical text and feature settings."""

    def __init__(self, folder):
        self.folder = Path(folder)

    def get(self, text, config=None):
        """Return checked cached features, or rebuild and save them."""
        if config is None:
            config = dict(FEATURE_CONFIG)
        elif isinstance(config, dict):
            config = dict(config)
        else:
            raise ValueError("feature configuration must be an object")
        _validate_config(config)
        digest = hashlib.sha256(text.encode()).hexdigest()
        key = hashlib.sha256(
            json.dumps({"source": digest, "config": config}, sort_keys=True).encode()
        ).hexdigest()
        path = self.folder / (key + ".json")
        if path.exists():
            try:
                cached = json.loads(path.read_text())
                expected_lines = len(text.split("\n"))
                if (
                    cached["key"] == key
                    and cached["source_sha256"] == digest
                    and cached["config"] == config
                    and cached["payload_sha256"] == payload_digest(cached)
                    and _valid_feature_rows(cached, expected_lines, config)
                ):
                    return cached
            except (ValueError, KeyError, TypeError):
                pass
        features = extract_features(text, config)
        self.folder.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.folder)
        try:
            with os.fdopen(fd, "w") as stream:
                json.dump(features, stream, separators=(",", ":"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return features
