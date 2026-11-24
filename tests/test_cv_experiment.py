from pathlib import Path
import runpy

MODULE = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "collection/expansion/cv_rules_backstop.py")
)
connected_groups = MODULE["connected_groups"]
nested_folds = MODULE["nested_folds"]


def test_nested_cv_keeps_projects_and_leakage_groups_together():
    entries = [
        {"id": "a", "project": "one", "leakage_group": "shared"},
        {"id": "b", "project": "two", "leakage_group": "shared"},
        {"id": "c", "project": "three", "leakage_group": "three"},
        {"id": "d", "project": "four", "leakage_group": "four"},
    ]
    groups = connected_groups(entries)
    assert any(set(ids) == {"a", "b"} for ids in groups.values())
    folds = nested_folds(groups, fold_count=3, seed=17)
    for outer, validation, training in folds:
        assert outer.isdisjoint(validation)
        assert outer.isdisjoint(training)
        assert validation.isdisjoint(training)


def test_nested_cv_assignment_is_deterministic():
    groups = {f"g{i}": [f"p{i}"] for i in range(9)}
    assert nested_folds(groups, seed=29) == nested_folds(groups, seed=29)
    assert nested_folds(groups, seed=29) != nested_folds(groups, seed=43)
