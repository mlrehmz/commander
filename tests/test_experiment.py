import json

import pytest

from helpcat import ParserEngine, parse_help
from helpcat.corpus import load_manifest, require_full_corpus
from helpcat.experiment import assembler_gate, flag_counts, main


def test_empty_corpus_never_passes_gate():
    assert not assembler_gate([])["passed"]
    with pytest.raises(ValueError, match="requires 36"):
        require_full_corpus({"entries": []})
    assert main(["final"]) == 1


def test_counts_use_exact_scope_and_spelling():
    a = parse_help(
        "Options:\n  -v, --verbose  Details", command_path=("demo",), engine=ParserEngine()
    )
    b = parse_help("Options:\n  -v  Details", command_path=("demo",), engine=ParserEngine())
    assert flag_counts(a, b) == {"tp": 1, "fp": 1, "fn": 0}
    b["command_path"] = ["other"]
    assert flag_counts(a, b) == {"tp": 0, "fp": 2, "fn": 1}


def test_metadata_leakage_detected_without_opening_test_files(tmp_path):
    manifest = tmp_path / "manifest.json"
    base = dict(
        id="a",
        project="project",
        leakage_group="group",
        family="unknown",
        split="familiar_test",
        input="missing",
        annotation="missing",
        raw_sha256="a" * 64,
        command_path=["demo"],
        tool_version="1",
        source_url="url",
        license_evidence="url",
        locale=None,
        terminal_width=None,
        synthetic=False,
    )
    other = dict(base, id="b", split="train")
    manifest.write_text(json.dumps({"version": 1, "entries": [base, other]}))
    with pytest.raises(ValueError, match="split leakage"):
        load_manifest(manifest)


def test_manifest_loader_uses_the_supplied_hashed_snapshot(tmp_path):
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"version":1,"entries":[]}')
    snapshot = b'{"version":1,"entries":[],"snapshot":true}'

    data, pages = load_manifest(manifest, splits=(), manifest_bytes=snapshot)

    assert data["snapshot"] is True
    assert pages == []


def test_test_tracks_require_verified_family_without_opening_files(tmp_path):
    base = dict(
        id="a",
        project="a",
        leakage_group="a",
        family="unknown",
        split="cobra_test",
        input="missing",
        annotation="missing",
        raw_sha256="a" * 64,
        command_path=["a"],
        tool_version="1",
        source_url="url",
        license_evidence="url",
        locale=None,
        terminal_width=None,
        synthetic=False,
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "entries": [base]}))
    with pytest.raises(ValueError, match="verified family"):
        load_manifest(manifest)


def test_identical_test_captures_need_same_leakage_group(tmp_path):
    base = dict(
        id="a",
        project="a",
        leakage_group="a",
        family="unknown",
        split="familiar_test",
        input="missing",
        annotation="missing",
        raw_sha256="a" * 64,
        command_path=["a"],
        tool_version="1",
        source_url="url",
        license_evidence="url",
        locale=None,
        terminal_width=None,
        synthetic=False,
    )
    other = dict(base, id="b", project="b", leakage_group="b")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "entries": [base, other]}))
    with pytest.raises(ValueError, match="duplicate content"):
        load_manifest(manifest)


def test_pilot_validation_reports_training_separately_from_development(capsys):
    assert main(["validate", "--manifest", "examples/synthetic-corpus/manifest.json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["training_pages"] == 1
    assert report["development_pages"] == 0


def test_neural_training_refuses_the_incomplete_pilot_manifest(tmp_path, capsys):
    assert (
        main(
            [
                "train-neural",
                "--manifest",
                "examples/synthetic-corpus/manifest.json",
                "--output-dir",
                str(tmp_path),
            ]
        )
        == 1
    )
    assert "train: requires 36 real projects" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_pilot_diagnostic_is_training_only_and_does_not_qualify_release():
    from helpcat.experiment import pilot_diagnostic

    _, pages = load_manifest("examples/synthetic-corpus/manifest.json")
    report = pilot_diagnostic(pages)
    assert report["training_pilot_only"]
    assert not report["release_qualified"]
    assert report["pages"] == 1
    assert report["reference_records"] == 1
    assert report["reference_spellings"] == 2
    assert report["oracle"]["counts"] == {"tp": 2, "fp": 0, "fn": 0}
    assert report["rules"]["counts"] == {"tp": 2, "fp": 0, "fn": 0}
    entry, source, annotation = pages[0]
    with pytest.raises(ValueError, match="training"):
        pilot_diagnostic([(dict(entry, split="dev"), source, annotation)])


def test_assembler_gate_rejects_evidence_audit_issues(monkeypatch):
    from copy import deepcopy

    reference = parse_help(
        "usage: demo\nOptions:\n  --name NAME  A name",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    labels = ["usage", "section_heading", "option_declaration"]

    def corrupt(*args):
        result = deepcopy(reference)
        result["flags"][0]["description"]["value"] = "not the source description"
        return result

    monkeypatch.setattr("helpcat.experiment.assemble", corrupt)
    entry = {"id": "demo-root", "command_path": ["demo"]}
    report = assembler_gate(
        [(entry, reference["source"], {"reference": reference, "labels": labels})]
    )

    assert report["evidence_audit_issues"] == 1
    assert not report["passed"]
    assert report["per_page"][0]["evidence_audit_findings"][0]["code"] == "transformation"
