from helpcat.reporting import (
    error_examples,
    field_metrics,
    option_summary,
    project_intervals,
    sample_errors,
)


def test_project_average_groups_multiple_pages_before_scoring():
    rows = [
        {"project": "a", "tp": 0, "fp": 0, "fn": 1},
        {"project": "a", "tp": 9, "fp": 0, "fn": 0},
        {"project": "b", "tp": 1, "fp": 0, "fn": 0},
    ]
    assert option_summary(rows)["project_macro_recall"] == 0.95
    intervals = project_intervals(rows)
    assert intervals["projects"] == 2
    assert intervals["resamples"] == 2000
    assert intervals["intervals"]["project_macro_recall"] == [0.9, 1.0]


def test_bootstrap_reports_undefined_precision_when_no_flags_are_emitted():
    rows = [{"project": "a", "tp": 0, "fp": 0, "fn": 2}]
    result = project_intervals(rows)
    assert result["defined_resamples"]["precision"] == 0
    assert result["intervals"]["precision"] is None
    assert result["intervals"]["recall"] == [0.0, 0.0]


def test_fields_distinguish_wrong_missing_and_unsupported_values():
    def catalog(flags):
        return {"command_path": ["demo"], "flags": flags}

    def flag(*aliases, **fields):
        return {"aliases": [{"value": alias} for alias in aliases], **fields}

    reference = catalog(
        [
            flag(
                "-v", "--verbose", description={"value": "Show  progress."}, arity={"value": "none"}
            ),
            flag("--name", default={"value": "old"}),
            flag("-t", "--time"),
        ]
    )
    prediction = catalog(
        [
            flag(
                "-v", "--verbose", description={"value": "Show progress."}, type={"value": "bool"}
            ),
            flag("--name", default={"value": "new"}),
            flag("--time"),
        ]
    )
    result = field_metrics(reference, prediction)
    assert result["alias_groups"] == {"tp": 2, "fp": 1, "fn": 1}
    assert result["fields"]["description"]["correct"] == 1
    assert result["fields"]["arity"]["missing"] == 1
    assert result["fields"]["type"]["unsupported"] == 1
    assert result["fields"]["default"]["incorrect"] == 1


def test_error_examples_link_false_flags_and_missed_declarations_to_source():
    def flag(name, line):
        return {
            "aliases": [
                {
                    "value": name,
                    "evidence": [{"line": line, "start": 2, "end": 2 + len(name)}],
                }
            ]
        }

    reference = {"command_path": ["demo"], "flags": [flag("--good", 2)]}
    prediction = {"command_path": ["demo"], "flags": [flag("--bad", 3)]}
    examples = error_examples(
        reference,
        prediction,
        "Options:\n  --good\n  --bad",
        page_id="demo-root",
    )
    assert [row["kind"] for row in examples] == ["false_flag", "missed_declaration"]
    assert [row["evidence"][0]["text"] for row in examples] == ["--bad", "--good"]
    assert all(row["page"] == "demo-root" for row in examples)


def test_error_sample_round_robins_across_error_kinds():
    examples = [
        {"kind": kind, "index": index}
        for kind, count in (
            ("missed_declaration", 5),
            ("alias_grouping", 2),
            ("semantic_inference", 1),
        )
        for index in range(count)
    ]
    sampled = sample_errors(examples, limit=5)
    assert [row["kind"] for row in sampled] == [
        "alias_grouping",
        "missed_declaration",
        "semantic_inference",
        "alias_grouping",
        "missed_declaration",
    ]
