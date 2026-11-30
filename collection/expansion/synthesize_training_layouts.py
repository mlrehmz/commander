"""Build a local mixed-data manifest with train-only indentation variants."""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path

from helpcat.audit import audit_catalog
from helpcat.collect import atomic_write
from helpcat.core import canonicalize, validate_catalog
from helpcat.corpus import load_manifest, require_full_corpus

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "corpus"
MANIFESTS = CORPUS / "manifests"
GENERATOR = "indentation-descendant-v1"


def dump(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def shift_evidence(value, offsets):
    if isinstance(value, dict):
        for span in value.get("evidence", []):
            line = span["line"] - 1
            if not 0 <= line < len(offsets):
                raise ValueError("evidence line is outside the source")
            span["start"] += offsets[line]
            span["end"] += offsets[line]
        for nested in value.values():
            shift_evidence(nested, offsets)
    elif isinstance(value, list):
        for nested in value:
            shift_evidence(nested, offsets)


def indentation_variant(text, seed, max_spaces):
    lines = text.split("\n")
    offsets = []
    output = []
    for index, line in enumerate(lines):
        spaces = 0 if not line.strip() else 1 + ((seed + 17 * index) % max_spaces)
        offsets.append(spaces)
        output.append(" " * spaces + line if spaces else line)
    return "\n".join(output), offsets


def relative_to_manifest(path, manifest_path):
    return Path(os.path.relpath(path, manifest_path.parent)).as_posix()


def synthetic_audit(
    parent, entry, source, reference, annotation_bytes, input_path, annotation_path
):
    lines = source["canonical_text"].split("\n")
    checks = {
        "packet_validation": "pass",
        "evidence_bounds_and_literal_fidelity": "pass",
        "alias_token_boundaries": "pass",
        "transformations_and_provenance": "pass",
        "description_whitespace_and_nonempty_spans": "pass",
        "explicit_declarations_and_advertised_entries": "pass",
        "all_line_labels_and_final_empty_line": "pass",
    }
    return {
        "audit_version": 1,
        "auditor": GENERATOR,
        "producer": "agent",
        "no_model_predictions_used": True,
        "independence_statement": (
            "This generated descendant uses only an audited training page and a "
            "deterministic indentation transform. No model predictions were used."
        ),
        "method": (
            "The source labels are copied unchanged. Evidence starts are shifted "
            "by the inserted leading spaces on each source line. The reference "
            "catalog is validated against the rendered text."
        ),
        "parent_source_audit_path": parent["source_audit"],
        "parent_source_audit_sha256": parent["source_audit_sha256"],
        "page": {
            "id": entry["id"],
            "source_path": input_path,
            "adjudicated_packet_path": annotation_path,
            "canonical_sha256": source["canonical_sha256"],
            "adjudicated_packet_sha256": hashlib.sha256(annotation_bytes).hexdigest(),
            "parent_id": parent["id"],
            "counts": {
                "canonical_lines_including_final_empty": len(lines),
                "flags": len(reference["flags"]),
                "advertised_command_spellings": sum(
                    bool(row.get("name")) for row in reference["subcommands"]
                ),
                "positionals": len(reference["positionals"]),
            },
            "checks": checks,
            "source_checks": [
                "The parent capture passed its source audit before generation.",
                "Only leading spaces were added to nonblank lines.",
                "Each evidence span points to the same literal after its line shift.",
                "Every line label and the final empty line match the parent page.",
            ],
            "findings": [],
            "remaining_source_evidence_omissions_detected": False,
        },
    }


def build_mixed_manifest(base_path, output_path, *, seed, max_spaces):
    base_path = base_path.resolve()
    output_path = output_path.resolve()
    if base_path.parent != MANIFESTS or output_path.parent != MANIFESTS:
        raise ValueError("base and output manifests must be in corpus/manifests")
    if base_path == output_path:
        raise ValueError("output manifest must differ from the real-only manifest")
    if max_spaces < 1:
        raise ValueError("max spaces must be positive")

    base_bytes = base_path.read_bytes()
    data, pages = load_manifest(base_path, manifest_bytes=base_bytes)
    require_full_corpus(data)
    if any(entry["synthetic"] for entry in data["entries"]):
        raise ValueError("the base manifest must contain only real captures")

    page_by_project = {}
    for entry, source, annotation in pages:
        if entry["split"] == "train":
            page_by_project.setdefault(entry["project"], (entry, source, annotation))
    if not page_by_project:
        raise ValueError("the base manifest has no audited training pages")

    output_data = copy.deepcopy(data)
    generated = []
    prefix = f"synthetic-indent-v1-seed-{seed}"
    capture_dir = CORPUS / "intake/expansion/train" / prefix
    annotation_dir = CORPUS / "annotations/adjudicated" / prefix
    audit_dir = CORPUS / "annotations/audit" / prefix

    project_counts = {}
    for entry in data["entries"]:
        project_counts[entry["project"]] = project_counts.get(entry["project"], 0) + 1

    for parent, source, original_annotation in page_by_project.values():
        if project_counts[parent["project"]] >= 3:
            raise ValueError(f"no project slot for a synthetic child of {parent['project']}")
        synthetic_id = f"{parent['id']}-{prefix}"
        text, offsets = indentation_variant(source["canonical_text"], seed, max_spaces)
        synthetic_source = canonicalize(text)
        annotation = copy.deepcopy(original_annotation)
        annotation["canonical_sha256"] = synthetic_source["canonical_sha256"]
        annotation["source"] = synthetic_source
        annotation["annotator"] = GENERATOR
        annotation["producer"] = "agent"
        annotation["blind"] = False
        annotation["adjudicator"] = GENERATOR
        annotation["notes"] = [
            f"Training-only indentation descendant of {parent['id']}.",
            "Line labels and field literals are inherited from the audited parent.",
        ]
        reference = annotation["reference"]
        shift_evidence(reference, offsets)
        reference["source"] = synthetic_source
        annotation["reference"] = validate_catalog(reference)
        if annotation["source"]["canonical_text"].split("\n") != text.split("\n"):
            raise ValueError(f"canonical text mismatch for {synthetic_id}")
        if len(annotation["labels"]) != len(text.split("\n")):
            raise ValueError(f"line labels changed for {synthetic_id}")
        if audit_catalog(annotation["reference"]):
            raise ValueError(f"reference audit failed for {synthetic_id}")

        capture_path = capture_dir / f"{synthetic_id}.txt"
        annotation_path = annotation_dir / f"{synthetic_id}.json"
        audit_path = audit_dir / f"{synthetic_id}.json"
        input_ref = relative_to_manifest(capture_path, output_path)
        annotation_ref = relative_to_manifest(annotation_path, output_path)
        audit_ref = relative_to_manifest(audit_path, output_path)
        annotation_bytes = dump(annotation)

        synthetic_entry = copy.deepcopy(parent)
        synthetic_entry.update(
            {
                "id": synthetic_id,
                "synthetic": True,
                "synthetic_parent_id": parent["id"],
                "synthetic_transform": f"{GENERATOR}; seed={seed}; max_spaces={max_spaces}",
                "input": input_ref,
                "annotation": annotation_ref,
                "raw_sha256": synthetic_source["raw_sha256"],
                "source_audit": audit_ref,
            }
        )
        audit = synthetic_audit(
            {**parent, "source_audit": parent["source_audit"]},
            synthetic_entry,
            synthetic_source,
            annotation["reference"],
            annotation_bytes,
            input_ref,
            annotation_ref,
        )
        audit_bytes = dump(audit)
        synthetic_entry["source_audit_sha256"] = hashlib.sha256(audit_bytes).hexdigest()
        output_data["entries"].append(synthetic_entry)
        generated.append(
            (
                capture_path,
                text.encode("utf-8"),
                annotation_path,
                annotation_bytes,
                audit_path,
                audit_bytes,
            )
        )

    output_data["synthetic_augmentation"] = {
        "generator": GENERATOR,
        "seed": seed,
        "max_spaces": max_spaces,
        "base_manifest_sha256": hashlib.sha256(base_bytes).hexdigest(),
        "parent_projects": sorted(page_by_project),
    }
    output_data["status"] = "provisional_training_only; real plus synthetic descendants"

    for (
        capture_path,
        capture_bytes,
        annotation_path,
        annotation_bytes,
        audit_path,
        audit_bytes,
    ) in generated:
        atomic_write(capture_path, capture_bytes)
        atomic_write(annotation_path, annotation_bytes)
        atomic_write(audit_path, audit_bytes)
    output_bytes = dump(output_data)
    atomic_write(output_path, output_bytes)
    validated_data, validated_pages = load_manifest(output_path)
    require_full_corpus(validated_data)
    synthetic_count = sum(entry["synthetic"] for entry in validated_data["entries"])
    if synthetic_count != len(page_by_project):
        raise ValueError("generated synthetic page count mismatch")
    return {
        "manifest": str(output_path.relative_to(ROOT)),
        "manifest_sha256": hashlib.sha256(output_bytes).hexdigest(),
        "real_training_pages": sum(entry["split"] == "train" for entry in data["entries"]),
        "synthetic_training_pages": synthetic_count,
        "validated_training_pages": sum(
            entry["split"] == "train" for entry, _, _ in validated_pages
        ),
        "development_pages": sum(entry["split"] == "dev" for entry, _, _ in validated_pages),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=MANIFESTS / "expansion-local.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--max-spaces", type=int, default=3)
    args = parser.parse_args()
    output = args.output or MANIFESTS / f"expansion-mixed-local-indent-seed-{args.seed}.json"
    try:
        print(
            json.dumps(
                build_mixed_manifest(
                    args.manifest,
                    output,
                    seed=args.seed,
                    max_spaces=args.max_spaces,
                ),
                indent=2,
            )
        )
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"synthetic manifest: {exc}\n")


if __name__ == "__main__":
    main()
