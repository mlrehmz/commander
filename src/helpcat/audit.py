"""Source-reference checks beyond JSON shape and substring fidelity."""

import re

from .core import validate_catalog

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
    validate_catalog(catalog)
    lines = catalog["source"]["canonical_text"].split("\n")
    issues = []

    def issue(path, code, message):
        issues.append({"path": path, "code": code, "message": message})

    def visit(value, path):
        if isinstance(value, dict):
            if "literal" in value:
                rule = value["rule"]
                literal = value["literal"]
                normalized = value["value"]
                expected = None
                if rule == "identity":
                    expected = literal
                elif rule == "join-description-whitespace":
                    expected = " ".join(literal.split())
                    if expected == literal:
                        issue(
                            path,
                            "unnecessary_transformation",
                            "Use identity for a description that needs no whitespace normalization.",
                        )
                elif rule == "expand-negatable":
                    match = re.fullmatch(r"--\[no-\]([\w-]+)", literal)
                    if not match or normalized not in ("--" + match[1], "--no-" + match[1]):
                        issue(
                            path, "transformation", "Expanded alias does not match source notation."
                        )
                elif rule == "expand-repeated-short-alias":
                    match = re.fullmatch(r"-([A-Za-z])(?:\|\1{2,})+", literal)
                    expected = (
                        {"-" + match[1] * len(part.lstrip("-")) for part in literal.split("|")}
                        if match
                        else set()
                    )
                    if normalized not in expected:
                        issue(
                            path,
                            "transformation",
                            "Expanded short alias does not match repeated-prefix notation.",
                        )
                    expected = None
                elif rule == "declaration-value-notation":
                    if normalized not in ("none", "required", "optional", "unknown"):
                        issue(path, "transformation", "Invalid arity interpretation.")
                if expected is not None and normalized != expected:
                    issue(
                        path,
                        "transformation",
                        "Normalized value does not match the documented rule.",
                    )
                provenance = "direct" if rule == "identity" else "deterministic_inference"
                if value["provenance"] != provenance:
                    issue(path, "provenance", "Provenance does not match transformation rule.")
            for key, child in value.items():
                visit(child, path + "/" + key)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, path + "/" + str(index))

    visit(catalog, "")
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

        arity = flag["arity"]
        if arity and arity["value"] == "none":
            issue(
                f"{flag_path}/arity",
                "unsupported_arity_none",
                "Rules v2 does not infer zero-value arity from an absent metavar; use unknown.",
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
