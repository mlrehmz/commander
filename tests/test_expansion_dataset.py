import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collection/expansion"))
from prepare_dataset import annotation_status, group_project_pages
from evaluate_dev import classification_metrics
import prepare_experiment_manifest as manifest_builder


def test_successful_retries_keep_their_own_plans(tmp_path, monkeypatch):
    expansion = tmp_path / "expansion"
    expansion.mkdir()
    plan = {
        "image": "sha256:" + "a" * 64,
        "captures": [{"id": "demo-root", "project": "demo", "command": ["demo", "--help"]}],
    }
    result = {
        "attempts": [
            {"id": "demo-root", "status": "ok", "sha256": "b" * 64},
            {"id": "other-root", "status": "timeout", "sha256": "c" * 64},
        ]
    }
    (expansion / "demo-retry-plan.json").write_text(json.dumps(plan))
    (expansion / "demo-retry-results.json").write_text(json.dumps(result))
    monkeypatch.setattr(manifest_builder, "EXPANSION", expansion)

    retries = manifest_builder.successful_retries()

    assert retries == {
        "demo-root": (
            plan["captures"][0],
            result["attempts"][0],
            plan["image"],
        )
    }


def test_familiar_formatter_requires_matching_version_and_traced_command():
    plan = {"tool_version": "1.0", "command_path": ["example"], "family": "unknown"}
    survey = {
        "status": "source_verified",
        "tool_version": "1.0",
        "commands_traced": ["example"],
        "formatter_family": "click",
    }
    assert manifest_builder.verified_formatter_family(plan, survey) == "click"
    assert (
        manifest_builder.verified_formatter_family({**plan, "tool_version": "2.0"}, survey)
        == "unknown"
    )
    assert (
        manifest_builder.verified_formatter_family({**plan, "command_path": ["other"]}, survey)
        == "unknown"
    )


def capture(identifier, project="bun", split="train", command_path=None):
    return {
        "id": identifier,
        "project": project,
        "reserved_split": split,
        "command_path": command_path if command_path is not None else [project],
    }


def test_groups_recursive_pages_under_one_project():
    rows = [
        capture("bun-root", command_path=["bun"]),
        capture("bun-install", command_path=["bun", "install"]),
    ]

    grouped = group_project_pages(rows, {"bun"})

    assert [row["id"] for row in grouped["bun"]] == ["bun-root", "bun-install"]


def test_rejects_more_than_three_invocations_for_a_project():
    rows = [capture(f"bun-{index}") for index in range(4)]

    with pytest.raises(ValueError, match="exceeds the 3-invocation limit"):
        group_project_pages(rows, {"bun"})


def test_rejects_duplicate_capture_ids():
    rows = [capture("bun-root"), capture("bun-root", command_path=["bun", "install"])]

    with pytest.raises(ValueError, match="Duplicate capture id"):
        group_project_pages(rows, {"bun"})


def test_rejects_an_invalid_command_path():
    rows = [capture("bun-root", command_path=[])]

    with pytest.raises(ValueError, match="invalid command path"):
        group_project_pages(rows, {"bun"})


def test_rejects_missing_or_unexpected_projects():
    with pytest.raises(ValueError, match="project coverage mismatch"):
        group_project_pages([capture("bun-root")], {"bun", "node"})


def test_rejects_a_project_split_mismatch():
    rows = [capture("bun-root"), capture("bun-install", split="dev")]

    with pytest.raises(ValueError, match="multiple splits"):
        group_project_pages(rows, {"bun"})


def test_development_evaluator_reports_observed_label_macro_f1():
    scores = classification_metrics(
        ["option_declaration", "prose"], ["option_declaration", "blank"]
    )
    assert scores == {
        "lines": 2,
        "accuracy": 0.5,
        "macro_f1_observed_labels": 1 / 3,
    }


def test_annotation_status_requires_a_hash_bound_source_audit(tmp_path):
    identifier = "demo-root"
    packet = {"adjudicated": True, "canonical_sha256": "a" * 64, "reference": {}}
    packet_bytes = json.dumps(packet).encode()
    packet_path = tmp_path / "corpus/annotations/adjudicated" / f"{identifier}.json"
    audit_path = tmp_path / "corpus/annotations/audit" / f"{identifier}.json"
    packet_path.parent.mkdir(parents=True)
    audit_path.parent.mkdir(parents=True)
    packet_path.write_bytes(packet_bytes)
    checks = {
        key: "pass"
        for key in (
            "packet_validation",
            "evidence_bounds_and_literal_fidelity",
            "alias_token_boundaries",
            "transformations_and_provenance",
            "explicit_declarations_and_advertised_entries",
            "all_line_labels_and_final_empty_line",
        )
    }
    audit_path.write_text(
        json.dumps(
            {
                "audit_version": 1,
                "auditor": "reviewer",
                "producer": "agent",
                "no_model_predictions_used": True,
                "page": {
                    "id": identifier,
                    "canonical_sha256": packet["canonical_sha256"],
                    "adjudicated_packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
                    "remaining_source_evidence_omissions_detected": False,
                    "findings": [],
                    "checks": checks,
                },
            }
        )
    )

    assert annotation_status(tmp_path, identifier) == "audited"
    packet_path.write_text(json.dumps({**packet, "extra": True}))
    assert annotation_status(tmp_path, identifier) == "review_required"
