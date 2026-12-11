"""Metrics for catalog comparisons and project-clustered uncertainty."""

import random
from collections import defaultdict

OPTION_COUNTS = ("tp", "fp", "fn")
FIELDS = ("arity", "description", "default", "choices", "type", "required_presence")
FIELD_COUNTS = ("correct", "incorrect", "missing", "unsupported")


def _project_counts(rows):
    projects = {}
    for row in rows:
        project = projects.setdefault(row["project"], dict.fromkeys(OPTION_COUNTS, 0))
        for key in OPTION_COUNTS:
            project[key] += row[key]
    return [projects[name] for name in sorted(projects)]


def _rate(numerator, denominator):
    return numerator / denominator if denominator else None


def _option_summary(projects):
    total = {key: sum(row[key] for row in projects) for key in OPTION_COUNTS}
    return {
        **total,
        "precision": _rate(total["tp"], total["tp"] + total["fp"]),
        "recall": _rate(total["tp"], total["tp"] + total["fn"]),
        "project_macro_precision": _rate(
            sum(_rate(row["tp"], row["tp"] + row["fp"]) or 0 for row in projects),
            len(projects),
        ),
        "project_macro_recall": _rate(
            sum(_rate(row["tp"], row["tp"] + row["fn"]) or 0 for row in projects),
            len(projects),
        ),
    }


def option_summary(rows):
    """Return pooled counts and supported precision and recall values."""
    return _option_summary(_project_counts(rows))


def _percentile(sorted_values, fraction):
    position = (len(sorted_values) - 1) * fraction
    left = int(position)
    right = min(left + 1, len(sorted_values) - 1)
    return sorted_values[left] + (sorted_values[right] - sorted_values[left]) * (position - left)


def project_intervals(rows, *, seed=17, resamples=2000):
    """Sample projects with replacement and keep their pages together."""
    projects = _project_counts(rows)
    if not projects or resamples < 1:
        raise ValueError("project intervals require projects and at least one resample")
    rng = random.Random(seed)
    samples = {
        key: []
        for key in ("precision", "recall", "project_macro_precision", "project_macro_recall")
    }
    for _ in range(resamples):
        summary = _option_summary(rng.choices(projects, k=len(projects)))
        for key, values in samples.items():
            if summary[key] is not None:
                values.append(summary[key])
    for values in samples.values():
        values.sort()
    return {
        "confidence": 0.95,
        "projects": len(projects),
        "resamples": resamples,
        "seed": seed,
        "defined_resamples": {key: len(values) for key, values in samples.items()},
        "intervals": {
            key: [_percentile(values, 0.025), _percentile(values, 0.975)] if values else None
            for key, values in samples.items()
        },
    }


def _groups(catalog):
    scope = tuple(catalog["command_path"])
    return {
        (scope, tuple(sorted(alias["value"] for alias in flag["aliases"]))): flag
        for flag in catalog["flags"]
    }


def _value(flag, field):
    value = flag.get(field)
    if value is None:
        return None
    value = value["value"]
    return " ".join(value.split()) if field == "description" else value


def field_metrics(reference, prediction):
    """Compare fields only where the scope and complete alias group match."""
    expected, actual = _groups(reference), _groups(prediction)
    matched = expected.keys() & actual.keys()
    fields = {field: dict.fromkeys(FIELD_COUNTS, 0) for field in FIELDS}
    for key in matched:
        for field, counts in fields.items():
            gold, predicted = _value(expected[key], field), _value(actual[key], field)
            if gold is None and predicted is None:
                continue
            if gold is None:
                counts["unsupported"] += 1
            elif predicted is None:
                counts["missing"] += 1
            elif gold == predicted:
                counts["correct"] += 1
            else:
                counts["incorrect"] += 1
    return {
        "alias_groups": {
            "tp": len(matched),
            "fp": len(actual.keys() - expected.keys()),
            "fn": len(expected.keys() - actual.keys()),
        },
        "fields": fields,
    }


def field_summary(rows):
    """Return per-field totals while keeping unsupported rates explicit."""
    fields = {}
    for field in FIELDS:
        counts = {key: sum(row["fields"][field][key] for row in rows) for key in FIELD_COUNTS}
        support = counts["correct"] + counts["incorrect"] + counts["missing"]
        fields[field] = {
            **counts,
            "support": support,
            "accuracy": _rate(counts["correct"], support),
        }
    return {
        "alias_groups": {
            key: sum(row["alias_groups"][key] for row in rows) for key in OPTION_COUNTS
        },
        "fields": fields,
    }


def _evidence(flag, field="aliases"):
    value = flag.get(field)
    if value is None and field == "aliases":
        value = flag.get("metavar")
    spans = []
    for record in value if isinstance(value, list) else [value]:
        if not record:
            continue
        spans.extend(record.get("evidence", ()))
    return spans


def error_examples(reference, prediction, canonical_text, *, page_id, limit=1000):
    """Return bounded, source-linked examples of catalog mismatches."""
    expected, actual = _groups(reference), _groups(prediction)
    lines = canonical_text.split("\n")
    examples = []

    def add(kind, key, gold, predicted, evidence):
        if len(examples) >= limit:
            return
        spans = [
            {
                "line": span["line"],
                "start": span["start"],
                "end": span["end"],
                "text": lines[span["line"] - 1][span["start"] : span["end"]],
            }
            for span in evidence
            if 1 <= span.get("line", 0) <= len(lines)
        ]
        examples.append(
            {
                "page": page_id,
                "kind": kind,
                "command_scope": list(key[0]),
                "alias_group": list(key[1]),
                "expected": gold,
                "predicted": predicted,
                "evidence": spans,
            }
        )

    scopes_expected = defaultdict(list)
    scopes_actual = defaultdict(list)
    for key, flag in expected.items():
        scopes_expected[key[0]].append((key, flag))
    for key, flag in actual.items():
        scopes_actual[key[0]].append((key, flag))
    for scope in sorted(scopes_expected.keys() | scopes_actual.keys()):
        gold_rows = scopes_expected[scope]
        predicted_rows = scopes_actual[scope]
        gold_by_alias = {
            alias["value"]: (key, flag) for key, flag in gold_rows for alias in flag["aliases"]
        }
        predicted_by_alias = {
            alias["value"]: (key, flag) for key, flag in predicted_rows for alias in flag["aliases"]
        }
        for spelling in sorted(predicted_by_alias.keys() - gold_by_alias.keys()):
            key, flag = predicted_by_alias[spelling]
            add("false_flag", key, None, spelling, _evidence(flag))
        for spelling in sorted(gold_by_alias.keys() - predicted_by_alias.keys()):
            key, flag = gold_by_alias[spelling]
            add("missed_declaration", key, spelling, None, _evidence(flag))
        common = gold_by_alias.keys() & predicted_by_alias.keys()
        grouping_errors = set()
        compared_fields = set()
        for spelling in sorted(common):
            gold_key, gold_flag = gold_by_alias[spelling]
            predicted_key, predicted_flag = predicted_by_alias[spelling]
            if gold_key != predicted_key:
                pair = (gold_key, predicted_key)
                if pair not in grouping_errors:
                    add(
                        "alias_grouping",
                        gold_key,
                        list(gold_key[1]),
                        list(predicted_key[1]),
                        _evidence(predicted_flag),
                    )
                    grouping_errors.add(pair)
                continue
            if gold_key in compared_fields:
                continue
            compared_fields.add(gold_key)
            for field in FIELDS:
                gold_value, predicted_value = (
                    _value(gold_flag, field),
                    _value(predicted_flag, field),
                )
                if gold_value != predicted_value:
                    kind = (
                        "description_attachment" if field == "description" else "semantic_inference"
                    )
                    add(
                        kind,
                        gold_key,
                        {field: gold_value},
                        {field: predicted_value},
                        _evidence(predicted_flag, field),
                    )
    return examples


def sample_errors(examples, *, limit=100):
    """Take a deterministic round-robin sample across error types."""
    groups = defaultdict(list)
    for example in examples:
        groups[example["kind"]].append(example)
    kinds = sorted(groups)
    sampled = []
    while len(sampled) < limit and any(groups[kind] for kind in kinds):
        for kind in kinds:
            if groups[kind] and len(sampled) < limit:
                sampled.append(groups[kind].pop(0))
    return sampled
