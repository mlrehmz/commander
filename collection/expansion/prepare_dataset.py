"""Verify capture bytes and prepare a source-only annotation inventory."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPANSION = ROOT / "collection/expansion"
GROUPS = (
    {"pip", "pip-tools", "pipenv"},
    {"invoke", "fabric"},
    {
        "containers/podman",
        "containers/buildah",
        "containers/skopeo",
        "docker/cli",
        "containerd/nerdctl",
    },
    {"anchore/syft", "anchore/grype"},
    {"sigstore/cosign", "sigstore/rekor"},
)


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def annotation_status(root, identifier, pilot_ids=()):
    if identifier in pilot_ids:
        return "audited"
    packet_path = root / "corpus/annotations/adjudicated" / f"{identifier}.json"
    if not packet_path.is_file():
        return "adjudication_pending"
    audit_path = root / "corpus/annotations/audit" / f"{identifier}.json"
    if not audit_path.is_file():
        return "audit_pending"
    packet_bytes = packet_path.read_bytes()
    packet = json.loads(packet_bytes)
    audit = load(audit_path)
    page = audit.get("page", {})
    checks = page.get("checks")
    required = {
        "packet_validation",
        "evidence_bounds_and_literal_fidelity",
        "alias_token_boundaries",
        "transformations_and_provenance",
        "explicit_declarations_and_advertised_entries",
        "all_line_labels_and_final_empty_line",
    }
    valid = (
        audit.get("audit_version") == 1
        and audit.get("no_model_predictions_used") is True
        and audit.get("auditor")
        and audit.get("producer") in {"agent", "human"}
        and packet.get("adjudicated") is True
        and "reference" in packet
        and page.get("id") == identifier
        and page.get("canonical_sha256") == packet.get("canonical_sha256")
        and page.get("adjudicated_packet_sha256") == hashlib.sha256(packet_bytes).hexdigest()
        and page.get("remaining_source_evidence_omissions_detected") is False
        and not page.get("findings")
        and isinstance(checks, dict)
        and required <= checks.keys()
        and all(value == "pass" for value in checks.values())
    )
    return "audited" if valid else "review_required"


def receipt_paths(root, splits, assignments, planned):
    # Receipts can contain captured output, so open only requested split folders.
    paths = []
    if "train" in splits:
        paths.extend(sorted((root / "corpus/intake").glob("*.receipt.json")))
    for split in ("train", "dev", "familiar_test"):
        if split in splits:
            paths.extend(sorted((root / "corpus/intake/expansion" / split).glob("*.receipt.json")))
    for family in ("cobra", "clap"):
        split = family + "_test"
        if split in splits:
            paths.extend(sorted((root / ".helpcat-heldout" / family).glob("*.receipt.json")))
    selected = []
    for path in paths:
        stored = load(path)
        project = stored.get("project") or planned.get(stored.get("id"), {}).get("project")
        if project not in assignments:
            continue
        if assignments[project] in splits:
            selected.append(path)
    return selected


def group_project_pages(rows, expected_projects, *, max_invocations=3):
    """Validate selected capture rows and group them by reserved project."""
    projects = defaultdict(list)
    ids = set()
    splits = {}
    for row in rows:
        identifier = row.get("id")
        project = row.get("project")
        if not identifier or not project:
            raise ValueError("Capture row is missing its id or project")
        command_path = row.get("command_path")
        if (
            not isinstance(command_path, list)
            or not command_path
            or any(not isinstance(part, str) or not part for part in command_path)
        ):
            raise ValueError(f"Capture {identifier} has an invalid command path")
        if identifier in ids:
            raise ValueError(f"Duplicate capture id: {identifier}")
        ids.add(identifier)
        split = row.get("reserved_split")
        if project in splits and splits[project] != split:
            raise ValueError(f"Project appears in multiple splits: {project}")
        splits[project] = split
        projects[project].append(row)
        if len(projects[project]) > max_invocations:
            raise ValueError(f"Project {project} exceeds the {max_invocations}-invocation limit")

    actual_projects = set(projects)
    if actual_projects != expected_projects:
        missing = sorted(expected_projects - actual_projects)
        unexpected = sorted(actual_projects - expected_projects)
        raise ValueError(
            f"Capture project coverage mismatch; missing={missing}, unexpected={unexpected}"
        )
    return projects


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--splits",
        nargs="+",
        choices=("train", "dev", "familiar_test", "cobra_test", "clap_test"),
        default=("train", "dev"),
        help="Reserved splits to inspect. Held-out files are excluded unless named explicitly.",
    )
    args = parser.parse_args(argv)
    pilot = load(ROOT / "corpus/manifests/pilot.json")["entries"]
    proposal = load(EXPANSION / "split-proposal.json")
    assignments = {row["project"]: row["reserved_split"] for row in proposal["projects"]}
    python = {
        row["project"]: row for row in load(EXPANSION / "python-family-survey.json")["projects"]
    }
    native = {row["project"]: row for row in load(EXPANSION / "native-survey.json")["projects"]}
    pilot_ids = {row["id"] for row in pilot}
    rows = []
    shingles = defaultdict(set)
    captures = []
    for plan in sorted(EXPANSION.glob("*-plan.json")):
        for item in load(plan)["captures"]:
            captures.append(item)
    planned = {item["id"]: item for item in captures}
    receipts = receipt_paths(ROOT, args.splits, assignments, planned)
    for path in receipts:
        stored = load(path)
        item = {**planned.get(stored["id"], {}), **stored}
        item["project"] = item.get("project") or planned.get(stored["id"], {}).get("project")
        capture = path.with_name(path.name.removesuffix(".receipt.json") + ".txt")
        if digest(capture) != item["sha256"]:
            raise ValueError(f"Capture differs from its receipt: {capture.name}")
        project = item["project"]
        tokens = re.findall(r"[\w-]+", capture.read_text(encoding="utf-8").casefold())
        shingles[project].update(zip(tokens, tokens[1:], tokens[2:], tokens[3:], tokens[4:]))
        family = item.get("family", "unknown")
        source = python.get(project) or native.get(project)
        if source:
            family = source.get("formatter_family") or source.get("family") or "unknown"
        group = next((sorted(group)[0] for group in GROUPS if project in group), project)
        rows.append(
            {
                "id": item["id"],
                "project": project,
                "capture": str(capture.relative_to(ROOT)),
                "receipt": str(path.relative_to(ROOT)),
                "raw_sha256": item["sha256"],
                "command_path": item["command_path"],
                "reserved_split": assignments[project],
                "candidate_leakage_group": group,
                "source_family": family,
                "annotation_status": annotation_status(ROOT, item["id"], pilot_ids),
            }
        )
    expected = {project for project, split in assignments.items() if split in args.splits}
    project_pages = group_project_pages(rows, expected)
    groups = {}
    hashes = {}
    for row in rows:
        groups.setdefault(row["candidate_leakage_group"], []).append(row)
        hashes.setdefault(row["raw_sha256"], []).append(row)
    crossing = {
        name: sorted({r["project"] for r in members})
        for name, members in groups.items()
        if len({r["reserved_split"] for r in members}) > 1
    }
    duplicates = [
        [r["project"] for r in members] for members in hashes.values() if len(members) > 1
    ]
    similarity_flags = []
    # Compare each project once, even when it has several captured pages.
    for left, right in combinations(sorted(project_pages), 2):
        a, b = shingles[left], shingles[right]
        overlap = len(a & b)
        if overlap < 20:
            continue
        score = overlap / len(a | b)
        containment = overlap / min(len(a), len(b))
        if score >= 0.5 or containment >= 0.8:
            similarity_flags.append(
                {
                    "projects": [left, right],
                    "jaccard": round(score, 4),
                    "containment": round(containment, 4),
                    "cross_split": assignments[left] != assignments[right],
                }
            )
    annotation_queue = {
        split: sorted(
            row["id"]
            for row in rows
            if row["reserved_split"] == split and row["annotation_status"] == "adjudication_pending"
        )
        for split in ("dev", "train", "familiar_test", "cobra_test", "clap_test")
    }
    audit_queue = {
        split: sorted(
            row["id"]
            for row in rows
            if row["reserved_split"] == split
            and row["annotation_status"] in {"audit_pending", "review_required"}
        )
        for split in ("dev", "train", "familiar_test", "cobra_test", "clap_test")
    }
    print(
        json.dumps(
            {
                "version": 1,
                "frozen": False,
                "projects": rows,
                "cross_split_candidate_groups": crossing,
                "exact_capture_duplicates": duplicates,
                "similarity_review_queue": similarity_flags,
                "primary_annotation_queue": annotation_queue,
                "source_audit_queue": audit_queue,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
