import json


def test_inventory_receipt_selection_excludes_unrequested_familiar_split(tmp_path):
    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location("prepare_dataset", "collection/expansion/prepare_dataset.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path / "corpus"
    dev = root / "intake/expansion/dev/dev.receipt.json"
    familiar = root / "intake/expansion/familiar_test/familiar.receipt.json"
    dev.parent.mkdir(parents=True)
    familiar.parent.mkdir(parents=True)
    dev.write_text(json.dumps({"id": "dev-tool-root"}))
    # A malformed, output-bearing receipt must stay unread for train/dev prep.
    familiar.write_text("not json; held-out output must stay closed")

    selected = module.receipt_paths(
        tmp_path,
        ("train", "dev"),
        {"dev-tool": "dev", "heldout-tool": "familiar_test"},
        {"dev-tool-root": {"project": "dev-tool"}},
    )

    assert selected == [dev]
