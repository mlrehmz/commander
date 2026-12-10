import json

import pytest

from helpcat import parse_help
from helpcat.commander import main, render
from helpcat.engines import load_engine
from helpcat.usage_rules import documented_conflicts


def catalog_for(usage):
    return parse_help(
        usage + "\n\n    -F, --file <file>  Read message from file\n"
        "    -m, --message <msg>  Commit message\n",
        command_path=("git", "commit"),
        engine=load_engine(),
    )


def test_continued_usage_preserves_source_and_blocks_conflicting_plan():
    line = "                  [-F <file> | -m <msg>]"
    catalog = catalog_for("usage: git commit [--dry-run]\n" + line)
    rules = documented_conflicts(catalog)
    assert len(rules) == 1
    assert rules[0]["options"] == ["-F", "-m"]
    evidence = rules[0]["evidence"]
    assert evidence["line"] == 2
    assert line[evidence["start"] : evidence["end"]] == evidence["literal"]

    supported = {"commit": {"-m": ("Commit message", 5)}}
    step = {"command": "commit", "options": {"-m": "Fix typo"}, "paths": []}
    assert render({"steps": [step]}, supported, rules={"commit": rules})[0] == [
        ["git", "commit", "-m", "Fix typo"],
    ]
    step["options"]["-F"] = "msg.txt"
    with pytest.raises(ValueError, match="Choose at most one of -F, -m"):
        render({"steps": [step]}, supported, rules={"commit": rules})


@pytest.mark.parametrize(
    "usage",
    [
        "usage: git commit [-F <file> | -m <msg>]...",
        "usage: git commit [-F <file> | -m <msg>] …",
        "usage: git commit [-F <file> | -m <msg>] [--message <msg>]",
        "usage: git commit [-F <file> | -m <msg>]\n   or: git commit -F <file> -m <msg>",
        "usage: git commit [[-F <file> | -m <msg>]\n                  [-F]]",
        "usage: git commit [<options>]",
    ],
)
def test_incomplete_or_ambiguous_usage_does_not_imply_a_conflict(usage):
    assert documented_conflicts(catalog_for(usage)) == []


def test_rules_command_reads_legacy_catalog_without_server(tmp_path, capsys):
    catalog = catalog_for("usage: git commit [-F <file> | -m <msg>]")
    path = tmp_path / "git.json"
    path.write_text(json.dumps({"pages": {"git commit": {"catalog": catalog}}}))
    assert main(["--catalog", str(path), "rules", "git", "commit"]) == 0
    assert "Choose at most one of -F, -m" in capsys.readouterr().out
