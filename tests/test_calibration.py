import math

from helpcat.calibration import evaluate_thresholds, select_operating_point, threshold_candidates
from helpcat.core import canonicalize
from helpcat.parser import ParserEngine, RulesTagger, assemble


def sample_page():
    text = "Options:\n  --one  One\n  --two  Two"
    source = canonicalize(text)
    path = ("demo",)
    reference = assemble(source, path, RulesTagger().predict(text.split("\n")), ParserEngine())
    return (
        {"project": "demo", "command_path": list(path)},
        source,
        {"reference": reference},
    )


def test_threshold_sweep_measures_assembled_catalogs_end_to_end():
    page = sample_page()
    predictions = [
        [("section_heading", 1.0), ("option_declaration", 0.4), ("option_declaration", 0.8)]
    ]
    rows = evaluate_thresholds([page], predictions, version="test")

    full = next(row for row in rows if row["threshold"] == 0.4)
    partial = next(row for row in rows if row["threshold"] > 0.4 and row["threshold"] <= 0.8)
    assert (full["tp"], full["fn"], full["accepted_flag_records"]) == (2, 0, 2)
    assert full["accepted_option_spellings"] == 2
    assert (partial["tp"], partial["fn"], partial["accepted_flag_records"]) == (1, 1, 1)
    assert partial["accepted_option_spellings"] == 1
    assert full["evidence_audit_issues"] == partial["evidence_audit_issues"] == 0


def test_operating_point_uses_audit_for_its_catalog_state(monkeypatch):
    predictions = [
        [("section_heading", 1.0), ("option_declaration", 0.4), ("option_declaration", 0.8)]
    ]

    def audit(catalog):
        return ["issue"] if len(catalog["flags"]) == 1 else []

    monkeypatch.setattr("helpcat.calibration.audit_catalog", audit)
    rows = evaluate_thresholds([sample_page()], predictions, version="test")
    assert {row["accepted_flag_records"]: row["evidence_audit_issues"] for row in rows} == {
        2: 0,
        1: 1,
        0: 0,
    }


def test_threshold_candidates_cover_distinct_score_outcomes():
    candidates = threshold_candidates([[("option_declaration", 0.5)]])
    assert 0.5 in candidates
    assert 0.0 in candidates
    assert 1.0 in candidates


def test_entry_scores_create_calibration_candidates_for_catalog_audit():
    candidates = threshold_candidates(
        [[("option_declaration", 0.5), ("subcommand_declaration", 0.2)]]
    )
    assert 0.2 in candidates
    assert math.nextafter(0.2, math.inf) in candidates
    assert 0.5 in candidates
    assert math.nextafter(0.5, math.inf) in candidates


def test_operating_point_requires_precision_coverage_and_clean_evidence():
    rows = [
        {
            "threshold": 0.2,
            "precision": 0.99,
            "accepted_flag_records": 500,
            "evidence_audit_issues": 0,
            "project_macro_recall": 0.8,
        },
        {
            "threshold": 0.3,
            "precision": 0.98,
            "accepted_flag_records": 600,
            "evidence_audit_issues": 0,
            "project_macro_recall": 0.9,
        },
        {
            "threshold": 0.4,
            "precision": 1.0,
            "accepted_flag_records": 499,
            "evidence_audit_issues": 0,
            "project_macro_recall": 0.95,
        },
        {
            "threshold": 0.5,
            "precision": 1.0,
            "accepted_flag_records": 600,
            "evidence_audit_issues": 1,
            "project_macro_recall": 0.95,
        },
        {
            "threshold": 0.6,
            "precision": 1.0,
            "accepted_flag_records": 600,
            "evidence_audit_issues": 0,
            "project_macro_recall": 0.82,
        },
        {
            "threshold": 0.7,
            "precision": 1.0,
            "accepted_flag_records": 600,
            "evidence_audit_issues": 0,
            "project_macro_recall": 0.82,
        },
    ]
    assert select_operating_point(rows) == rows[4]
    assert select_operating_point(rows, minimum_records=700) is None
