import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "collection/expansion"))
from prepare_dataset import group_project_pages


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
