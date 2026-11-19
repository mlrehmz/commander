import hashlib
import json
from pathlib import Path

from helpcat.core import canonicalize
from helpcat.corpus import load_manifest


def test_synthetic_input_matches_its_manifest_and_reference():
    folder = Path("examples/synthetic-corpus")
    data = json.loads((folder / "manifest.json").read_text())
    entry = data["entries"][0]
    raw = (folder / entry["input"]).read_bytes()
    packet = json.loads((folder / entry["annotation"]).read_text())
    assert entry["synthetic"] is True
    assert entry["split"] == "train"
    assert hashlib.sha256(raw).hexdigest() == entry["raw_sha256"]
    assert canonicalize(raw.decode("utf-8"))["canonical_sha256"] == packet["canonical_sha256"]
    assert packet["adjudicated"] is True


def test_synthetic_fixture_loads_only_as_training_data():
    _, pages = load_manifest("examples/synthetic-corpus/manifest.json")
    assert len(pages) == 1
    assert pages[0][0]["synthetic"] is True
    assert pages[0][0]["split"] == "train"
    _, development = load_manifest("examples/synthetic-corpus/manifest.json", splits=("dev",))
    assert development == []
