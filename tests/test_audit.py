from copy import deepcopy

import pytest

from helpcat import ParserEngine, parse_help, validate_catalog
from helpcat.audit import audit_catalog
from helpcat.core import field


def test_substring_is_not_evidence_for_separately_advertised_alias():
    cat = parse_help(
        "Options:\n  --quiet, -q  Less output", command_path=("demo",), engine=ParserEngine()
    )
    assert audit_catalog(cat) == []
    bad = deepcopy(cat)
    bad["flags"][0]["aliases"][1]["evidence"][0].update(start=3, end=5)
    issues = audit_catalog(bad)
    assert any(i["code"] == "alias_token_boundary" for i in issues)
    assert bad["flags"][0]["aliases"][1]["evidence"][0]["start"] == 3


def test_reference_audit_checks_transformations():
    cat = parse_help(
        "Options:\n  -v  More\n      output", command_path=("demo",), engine=ParserEngine()
    )
    bad = deepcopy(cat)
    bad["flags"][0]["description"]["value"] = "More  output"
    assert any(i["code"] == "transformation" for i in audit_catalog(bad))
    with pytest.raises(ValueError, match="transformation"):
        validate_catalog(bad)


def test_reference_audit_rejects_zero_arity_from_a_missing_metavar():
    cat = parse_help("Options:\n  -v  More", command_path=("demo",), engine=ParserEngine())
    bad = deepcopy(cat)
    bad["flags"][0]["arity"] = field(
        bad["source"]["canonical_text"].split("\n"),
        [(2, 2, 4)],
        value="none",
        rule="declaration-value-notation",
    )
    bad["flags"][0]["takes_value"] = False

    assert any(i["code"] == "unsupported_arity_none" for i in audit_catalog(bad))


def test_reference_audit_requires_complete_inline_defaults():
    cat = parse_help(
        "Options:\n  --mode  Select mode (default:  fast)",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    assert cat["flags"][0]["default"]["value"] == "fast"
    assert audit_catalog(cat) == []

    bad = deepcopy(cat)
    bad["flags"][0]["default"] = None
    assert any(i["code"] == "missing_default" for i in audit_catalog(bad))

    upper = parse_help(
        "Options:\n  --mode  Select mode (Default: fast)",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    assert upper["flags"][0]["default"]["value"] == "fast"
    assert audit_catalog(upper) == []


def test_reference_audit_allows_unknown_for_wrapped_or_prose_defaults():
    cat = parse_help(
        "Options:\n  --mode MODE  Select mode (default is auto)\n"
        "  --style STYLE  Select style [default:\n    fast]",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    assert len(cat["flags"]) == 2
    for option in cat["flags"]:
        option["default"] = None

    assert audit_catalog(cat) == []


def test_reference_audit_requires_inline_delimited_choices():
    cat = parse_help(
        "Options:\n  --mode {fast,slow}  Select mode",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    assert cat["flags"][0]["choices"]["value"] == "fast,slow"
    assert audit_catalog(cat) == []

    bad = deepcopy(cat)
    bad["flags"][0]["choices"] = None
    assert any(i["code"] == "missing_choices" for i in audit_catalog(bad))


def test_reference_audit_rejects_undelimited_choice_lists():
    text = "Options:\n  --mode  Select mode\n    o fast\n    o slow"
    cat = parse_help(text, command_path=("demo",), engine=ParserEngine())
    bad = deepcopy(cat)
    lines = text.split("\n")
    bad["flags"][0]["choices"] = field(lines, [(3, 6, 10), (4, 6, 10)])

    assert any(i["code"] == "unsupported_choices" for i in audit_catalog(bad))


def test_reference_audit_rejects_choice_spacing_not_supported_by_the_parser():
    text = "Options:\n  --mode {fast, slow}  Select mode"
    cat = parse_help(text, command_path=("demo",), engine=ParserEngine())
    line = text.split("\n")[1]
    start = line.index("fast, slow")
    cat["flags"][0]["choices"] = field(text.split("\n"), [(2, start, start + len("fast, slow"))])

    assert any(i["code"] == "unsupported_choices" for i in audit_catalog(cat))


def test_reference_audit_rejects_aliases_that_include_their_metavar():
    cat = parse_help(
        "Options:\n  --report DIR  Write a report",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    bad = deepcopy(cat)
    bad["flags"][0]["aliases"][0] = field(
        bad["source"]["canonical_text"].split("\n"),
        [(2, 2, 14)],
    )

    assert any(i["code"] == "alias_token_boundary" for i in audit_catalog(bad))


def test_reference_audit_rejects_unnecessary_description_normalization():
    cat = parse_help(
        "Options:\n  -v  More output",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    bad = deepcopy(cat)
    description = bad["flags"][0]["description"]
    span = description["evidence"][0]
    bad["flags"][0]["description"] = field(
        bad["source"]["canonical_text"].split("\n"),
        [(span["line"], span["start"], span["end"])],
        rule="join-description-whitespace",
    )

    assert any(i["code"] == "unnecessary_transformation" for i in audit_catalog(bad))


def test_public_validator_rejects_unnecessary_description_normalization():
    from helpcat import validate_catalog

    cat = parse_help(
        "Options:\n  -v  More output",
        command_path=("demo",),
        engine=ParserEngine(),
    )
    description = cat["flags"][0]["description"]
    span = description["evidence"][0]
    cat["flags"][0]["description"] = field(
        cat["source"]["canonical_text"].split("\n"),
        [(span["line"], span["start"], span["end"])],
        rule="join-description-whitespace",
    )

    with pytest.raises(ValueError, match="unnecessary transformation"):
        validate_catalog(cat)
