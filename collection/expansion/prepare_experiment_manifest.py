"""Build a provisional training manifest without opening closed-split captures."""

import argparse
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPANSION = ROOT / "collection/expansion"
MANIFEST = ROOT / "corpus/manifests/expansion-local.json"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def result_rows(path):
    value = read(path)
    return value.get("attempts", []) if isinstance(value, dict) else value


def successful_retries():
    retries = {}
    for results_path in sorted(EXPANSION.glob("*-retry-results.json")):
        plan_path = results_path.with_name(results_path.name.replace("-results", "-plan"))
        plan = read(plan_path)
        plans = {row["id"]: row for row in plan["captures"]}
        for result in result_rows(results_path):
            identifier = result["id"]
            if result["status"] != "ok":
                continue
            if identifier in retries:
                raise ValueError(f"multiple successful retries for {identifier}")
            retries[identifier] = plans[identifier], result, plan["image"]
    return retries


def familiar_test_plans(assignments):
    base = read(EXPANSION / "familiar_test-plan.json")["captures"]
    additions_path = EXPANSION / "familiar_test_additions-plan.json"
    if not additions_path.is_file():
        return base

    additions = read(additions_path)
    replacements = additions.get("replaces", [])
    if not isinstance(replacements, list) or any(
        not isinstance(project, str) or not project for project in replacements
    ):
        raise ValueError("familiar-test replacements must be a list of project names")
    if len(replacements) != len(set(replacements)):
        raise ValueError("duplicate familiar-test replacement project")
    replacement_projects = set(replacements)

    base_projects = {item["project"] for item in base}
    if not replacement_projects <= base_projects:
        raise ValueError("familiar-test replacements must name projects in the base plan")
    if any(project in assignments for project in replacement_projects):
        raise ValueError(
            "replaced familiar-test projects must be removed from the split proposal"
        )

    captures = additions.get("captures", [])
    if not isinstance(captures, list) or any(
        not isinstance(item, dict) for item in captures
    ):
        raise ValueError("familiar-test captures must be a list of capture plans")
    if replacement_projects & {item["project"] for item in captures}:
        raise ValueError("a familiar-test replacement cannot retain the removed project")
    plans = [item for item in base if item["project"] not in replacement_projects] + captures
    identifiers = [item["id"] for item in plans]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("duplicate familiar-test capture id")
    return plans


def verified_formatter_family(plan, survey):
    if plan.get("family", "unknown") != "unknown":
        return plan["family"]
    if (
        survey.get("status") == "source_verified"
        and survey.get("tool_version") == plan["tool_version"]
        and len(plan["command_path"]) == 1
        and plan["command_path"][0] in survey.get("commands_traced", ())
    ):
        return survey.get("formatter_family") or "unknown"
    return "unknown"


def relative(path, base):
    return Path(os.path.relpath(path, base)).as_posix()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=MANIFEST)
    parser.add_argument("--inventory", type=Path, default=EXPANSION / "dataset-inventory.json")
    args = parser.parse_args(argv)
    output = args.output if args.output.is_absolute() else ROOT / args.output
    if output.parent.resolve() != (ROOT / "corpus/manifests").resolve():
        raise ValueError("manifest output must be directly under corpus/manifests")

    pilot = read(ROOT / "corpus/manifests/pilot.json")
    pilot_entries = {entry["id"]: entry for entry in pilot["entries"]}
    inventory_bytes = args.inventory.read_bytes()
    inventory = json.loads(inventory_bytes)
    proposal = read(EXPANSION / "split-proposal.json")
    python_surveys = {
        row["project"]: row for row in read(EXPANSION / "python-family-survey.json")["projects"]
    }
    assignments = {item["project"]: item["reserved_split"] for item in proposal["projects"]}
    plans = {}
    for path in sorted(EXPANSION.glob("*-plan.json")):
        for item in read(path).get("captures", []):
            plans[item["id"]] = item
    for item in read(EXPANSION / "bun-plan.json")["captures"]:
        plans[item["id"]] = item

    entries = []
    for row in inventory["projects"]:
        identifier, project = row["id"], row["project"]
        if assignments.get(project) != row["reserved_split"]:
            raise ValueError(f"split assignment changed for {project}")
        if row["annotation_status"] != "audited":
            raise ValueError(f"source audit is not complete: {identifier}")
        if identifier in pilot_entries:
            entry = dict(pilot_entries[identifier])
            entry["family"] = verified_formatter_family(
                {
                    "family": entry["family"],
                    "tool_version": entry["tool_version"],
                    "command_path": entry["command_path"],
                },
                python_surveys.get(project, {}),
            )
        else:
            plan = plans[identifier]
            annotation = ROOT / "corpus/annotations/adjudicated" / f"{identifier}.json"
            audit = ROOT / "corpus/annotations/audit" / f"{identifier}.json"
            if not annotation.is_file() or not audit.is_file():
                raise ValueError(f"missing adjudication or source audit: {identifier}")
            entry = {
                "id": identifier,
                "project": project,
                "leakage_group": plan.get("leakage_group", row["candidate_leakage_group"]),
                "family": row["source_family"],
                "command_path": row["command_path"],
                "tool_version": plan["tool_version"],
                "source_url": plan["source_url"],
                "locale": "C.UTF-8",
                "terminal_width": 80,
                "synthetic": bool(plan.get("synthetic", False)),
                "split": row["reserved_split"],
                "input": relative(ROOT / row["capture"], output.parent),
                "annotation": relative(annotation, output.parent),
                "raw_sha256": row["raw_sha256"],
                "license_evidence": plan["license_evidence"],
                "source_audit": relative(audit, output.parent),
                "source_audit_sha256": digest(audit),
                "capture_status": "ok",
            }
        entry["split"] = row["reserved_split"]
        entries.append(entry)

    statuses = {row["id"]: row for row in result_rows(EXPANSION / "capture-results.json")}
    retries = successful_retries()
    survey_by_split = {}
    for split in ("cobra_test", "clap_test"):
        family = split.removesuffix("_test")
        survey = read(EXPANSION / f"{family}-survey.json")
        survey_by_split[split] = {item["project"]: item for item in survey["projects"]}
        results = read(EXPANSION / f"{family}-capture-results.json")
        statuses.update({row["id"]: row for row in results})

    heldout_plans = familiar_test_plans(assignments)
    for split in ("cobra_test", "clap_test"):
        family = split.removesuffix("_test")
        heldout_plans.extend(read(EXPANSION / f"{family}-capture-plan.json")["captures"])

    for plan in heldout_plans:
        identifier, project = plan["id"], plan["project"]
        split = (
            plan["reserved_split"]
            if "reserved_split" in plan
            else ("cobra_test" if plan.get("family") == "cobra" else "clap_test")
        )
        if assignments.get(project) != split:
            raise ValueError(f"split assignment changed for {project}")
        result = statuses.get(identifier)
        if identifier in retries:
            retry_plan, result, _image = retries[identifier]
            if any(retry_plan[key] != plan[key] for key in ("project", "command_path")):
                raise ValueError(f"retry does not match reserved capture: {identifier}")
            plan = {**plan, **retry_plan}
        if result is None:
            raise ValueError(f"no capture status/hash for reserved project: {identifier}")
        family = (
            split.removesuffix("_test")
            if split in ("cobra_test", "clap_test")
            else verified_formatter_family(plan, python_surveys.get(project, {}))
        )
        survey = survey_by_split.get(split, {}).get(project, {})
        license_path = plan.get("license_evidence")
        if not license_path and split in survey_by_split:
            license_path = survey.get("license_evidence")
            if isinstance(license_path, dict):
                license_path = f"collection/expansion/{split.removesuffix('_test')}-survey.json"
        if not license_path:
            license_path = f"collection/expansion/{split.removesuffix('_test')}-survey.json"
        entries.append(
            {
                "id": identifier,
                "project": project,
                "leakage_group": plan.get("leakage_group")
                or survey.get("leakage_group")
                or project,
                "family": family,
                "command_path": plan["command_path"],
                "tool_version": plan["tool_version"],
                "source_url": plan.get("source_url")
                or survey.get("source_url")
                or survey.get("repository"),
                "locale": "C.UTF-8",
                "terminal_width": 80,
                "synthetic": bool(plan.get("synthetic", False)),
                "split": split,
                "input": f"closed/{split}/{identifier}.txt",
                "annotation": f"closed/{split}/{identifier}.json",
                "raw_sha256": result["sha256"],
                "license_evidence": license_path,
                "capture_status": result["status"],
            }
        )

    counts = {
        split: len({entry["project"] for entry in entries if entry["split"] == split})
        for split in ("train", "dev", "familiar_test", "cobra_test", "clap_test")
    }
    expected = {"train": 36, "dev": 12, "familiar_test": 12, "cobra_test": 20, "clap_test": 20}
    if counts != expected:
        raise ValueError(f"reserved project counts mismatch: {counts}")
    data = {
        "version": 1,
        "frozen": False,
        "status": "provisional_training_only; closed splits are metadata reservations",
        "require_source_audit": True,
        "grouping_review_complete": False,
        "counts": counts,
        "input_hashes": {
            "dataset_inventory": hashlib.sha256(inventory_bytes).hexdigest(),
            "split_proposal": digest(EXPANSION / "split-proposal.json"),
        },
        "entries": entries,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        json.dumps({"manifest": str(output), "entries": len(entries), "projects": counts}, indent=2)
    )


if __name__ == "__main__":
    main()
