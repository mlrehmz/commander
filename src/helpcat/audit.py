"""Source-reference checks beyond JSON shape and substring fidelity."""

import re

from .core import _catalog_contract_issues, _catalog_validator

DEFAULT_PAREN = re.compile(r"\(default:[ \t]*([^()\n]+)\)", re.IGNORECASE)
DEFAULT_BRACKET = re.compile(r"\[default:[ \t]*([^\[\]\n]+)\]", re.IGNORECASE)
CHOICE_COMMA = re.compile(r"[\w.+-]+(?:,[\w.+-]+)+")
CHOICE_PIPE = re.compile(r"[\w.+-]+(?:\|[\w.+-]+)+")


def _explicit_defaults(text):
    return [
        match.group(1).strip()
        for pattern in (DEFAULT_PAREN, DEFAULT_BRACKET)
        for match in pattern.finditer(text)
    ]


def _choice_pattern(text):
    return bool(CHOICE_COMMA.fullmatch(text) or CHOICE_PIPE.fullmatch(text))


def _choice_marker(field, lines):
    if not field or len(field["evidence"]) != 1 or not _choice_pattern(field["literal"]):
        return False
    span = field["evidence"][0]
    line = lines[span["line"] - 1]
    before = line[span["start"] - 1] if span["start"] else ""
    after = line[span["end"] : span["end"] + 1]
    return (before, after) in (("{", "}"), ("[", "]")) and (
        (before == "{" and "," in field["literal"]) or (before == "[" and "|" in field["literal"])
    )


def _default_marker(field, lines):
    if not field or len(field["evidence"]) != 1:
        return None
    span = field["evidence"][0]
    line = lines[span["line"] - 1]
    value = line[span["start"] : span["end"]]
    if field["literal"] != field["value"] or field["literal"] != value:
        return None
    for pattern in (DEFAULT_PAREN, DEFAULT_BRACKET):
        for match in pattern.finditer(line):
            raw = match.group(1)
            start = match.start(1) + len(raw) - len(raw.lstrip())
            end = match.start(1) + len(raw.rstrip())
            if (start, end) == (span["start"], span["end"]) and raw.strip() == value:
                return value
    return None


def audit_catalog(catalog):
    """Return evidence errors in a schema-valid catalog.

    Check source spans, literal text, token bounds, and allowed transforms.
    An empty list means these checks found no issue; it is not an accuracy score."""
    _catalog_validator().validate(catalog)
    issues = _catalog_contract_issues(catalog)
    if any(
        finding["code"] in ("source_text", "evidence_bounds", "evidence_literal")
        for finding in issues
    ):
        return issues
    lines = catalog["source"]["canonical_text"].split("\n")

    def issue(path, code, message):
        issues.append({"path": path, "code": code, "message": message})

    for i, flag in enumerate(catalog["flags"]):
        flag_path = f"/flags/{i}"
        for j, alias in enumerate(flag["aliases"]):
            path = f"{flag_path}/aliases/{j}"
            if any(char.isspace() for char in alias["literal"] + alias["value"]):
                issue(path, "alias_token_boundary", "An alias must contain exactly one token.")
            if len(alias["evidence"]) != 1:
                issue(path, "alias_token_boundary", "Alias evidence must be one declaration token.")
                continue
            span = alias["evidence"][0]
            line = lines[span["line"] - 1]
            before = line[span["start"] - 1] if span["start"] else ""
            after = line[span["end"] : span["end"] + 1]
            attached = False
            meta = flag["metavar"]
            if meta and flag["arity"] and flag["arity"]["value"] == "required":
                attached = any(
                    s["line"] == span["line"] and s["start"] == span["end"]
                    for s in meta["evidence"]
                )
            if (before and re.match(r"[\w-]", before)) or (
                after and re.match(r"[\w-]", after) and not attached
            ):
                issue(
                    path,
                    "alias_token_boundary",
                    "Span selects part of another token, not an advertised alias.",
                )

        description = flag["description"]
        defaults = _explicit_defaults(description["literal"]) if description else []
        default = flag["default"]
        if default is None:
            if len(defaults) == 1:
                issue(
                    f"{flag_path}/default",
                    "missing_default",
                    "A single complete inline default marker is present in the description.",
                )
        elif (
            len(defaults) != 1
            or default["value"] != defaults[0]
            or _default_marker(default, lines) is None
        ):
            issue(
                f"{flag_path}/default",
                "unsupported_default",
                "Defaults require one complete, single-line (default: VALUE) or [default: VALUE] marker.",
            )

        choices = flag["choices"]
        if choices is not None and not _choice_marker(choices, lines):
            issue(
                f"{flag_path}/choices",
                "unsupported_choices",
                "Choices require a simple inline {a,b} or [a|b] source form with delimiters excluded.",
            )
        elif choices is None and flag["metavar"]:
            metavar = flag["metavar"]["literal"]
            comma = re.fullmatch(r"\{([^{}]+)\}", metavar)
            pipe = re.fullmatch(r"\[([^\[\]]+)\]", metavar)
            if (comma and CHOICE_COMMA.fullmatch(comma.group(1))) or (
                pipe and CHOICE_PIPE.fullmatch(pipe.group(1))
            ):
                issue(
                    f"{flag_path}/choices",
                    "missing_choices",
                    "The metavar contains an explicit choice set that is not represented.",
                )
    return issues
