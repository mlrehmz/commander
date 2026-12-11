"""Canonical text, evidence fields, and catalog validation."""

import hashlib
import json
import re
from functools import lru_cache
from importlib.resources import files

from jsonschema import Draft202012Validator

VERSION = "1.0"
MAX_INPUT_BYTES = 1024 * 1024
MAX_LINES = 10000
MAX_LINE_LENGTH = 4096
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
LABELS = (
    "usage",
    "section_heading",
    "option_declaration",
    "option_continuation",
    "description_continuation",
    "subcommand_declaration",
    "positional_declaration",
    "prose",
    "blank",
    "other",
)


def canonicalize(text):
    """Return canonical text and its hashes without running a command.

    All catalog line and column spans refer to this returned text."""
    if not isinstance(text, str):
        raise ValueError("input must be UTF-8 text")
    try:
        raw = text.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("invalid UTF-8 text") from exc
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("input exceeds 1 MiB")
    canonical = ANSI.sub("", text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n"))
    if any((ord(c) < 32 and c not in "\n\t") or 127 <= ord(c) <= 159 for c in canonical):
        raise ValueError("unsupported terminal control")
    lines = canonical.split("\n")
    if len(lines) > MAX_LINES or any(len(line) > MAX_LINE_LENGTH for line in lines):
        raise ValueError("line count or line length limit exceeded")
    return {
        "raw_sha256": hashlib.sha256(raw).hexdigest(),
        "canonical_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
        "canonical_text": canonical,
        "normalization_version": VERSION,
        "capture_metadata": {},
    }


def field(lines, spans, *, value=None, rule="identity"):
    """Build a source-backed value with its literal text and evidence spans."""
    evidence = [{"line": line, "start": start, "end": end} for line, start, end in spans]
    literal = "\n".join(lines[line - 1][start:end] for line, start, end in spans)
    return {
        "value": literal if value is None else value,
        "literal": literal,
        "evidence": evidence,
        "rule": rule,
        "provenance": "direct" if rule == "identity" else "deterministic_inference",
    }


@lru_cache(maxsize=1)
def _catalog_validator():
    schema = json.loads(files("helpcat").joinpath("schemas/catalog-1.0.json").read_text())
    return Draft202012Validator(schema)


def _catalog_contract_issues(catalog):
    """Return trust-boundary issues after the catalog matches its JSON schema."""
    issues = []

    def issue(path, code, message):
        issues.append({"path": path, "code": code, "message": message})

    source = catalog["source"]
    canonical_text = source["canonical_text"]
    try:
        normalized = canonicalize(canonical_text)["canonical_text"]
    except (UnicodeError, ValueError):
        issue("/source/canonical_text", "source_text", "Canonical source text is invalid.")
    else:
        if normalized != canonical_text:
            issue("/source/canonical_text", "source_text", "Source text is not canonical.")
    try:
        canonical_hash = hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
    except UnicodeError:
        canonical_hash = None
    if canonical_hash != source["canonical_sha256"]:
        issue(
            "/source/canonical_sha256",
            "canonical_hash",
            "canonical hash does not match source text.",
        )

    lines = canonical_text.split("\n")

    def visit(value, path):
        if isinstance(value, dict):
            if "literal" in value:
                chunks = []
                valid_spans = True
                for index, span in enumerate(value["evidence"]):
                    span_path = f"{path}/evidence/{index}"
                    line_number = span["line"]
                    if not 1 <= line_number <= len(lines):
                        issue(span_path, "evidence_bounds", "Evidence line out of bounds.")
                        valid_spans = False
                        continue
                    line = lines[line_number - 1]
                    if not 0 <= span["start"] < span["end"] <= len(line):
                        issue(span_path, "evidence_bounds", "Evidence column out of bounds.")
                        valid_spans = False
                        continue
                    chunks.append(line[span["start"] : span["end"]])
                if valid_spans and "\n".join(chunks) != value["literal"]:
                    issue(path, "evidence_literal", "Evidence literal does not match source text.")

                rule = value["rule"]
                literal = value["literal"]
                normalized_value = value["value"]
                expected = None
                if rule == "identity":
                    expected = literal
                elif rule == "join-description-whitespace":
                    expected = " ".join(literal.split())
                    if expected == literal:
                        issue(
                            path,
                            "unnecessary_transformation",
                            "unnecessary transformation: use identity when whitespace does not change.",
                        )
                elif rule == "expand-negatable":
                    match = re.fullmatch(r"--\[no-\]([\w-]+)", literal)
                    allowed = {"--" + match[1], "--no-" + match[1]} if match else set()
                    if normalized_value not in allowed:
                        issue(
                            path,
                            "transformation",
                            "Expanded alias does not match source notation.",
                        )
                elif rule == "expand-repeated-short-alias":
                    match = re.fullmatch(r"-([A-Za-z])(?:\|\1{2,})+", literal)
                    allowed = (
                        {"-" + match[1] * len(part.lstrip("-")) for part in literal.split("|")}
                        if match
                        else set()
                    )
                    if normalized_value not in allowed:
                        issue(
                            path,
                            "transformation",
                            "expanded short alias transformation does not match repeated-prefix notation.",
                        )
                elif rule == "declaration-value-notation":
                    if normalized_value == "none":
                        issue(
                            path,
                            "unsupported_arity_none",
                            "Rules v2 does not infer zero-value arity from absent notation.",
                        )
                    elif normalized_value not in ("required", "optional"):
                        issue(path, "invalid_arity", "Invalid declaration arity interpretation.")

                if expected is not None and normalized_value != expected:
                    issue(
                        path,
                        "transformation",
                        "normalized value transformation does not match the documented rule.",
                    )
                provenance = "direct" if rule == "identity" else "deterministic_inference"
                if value["provenance"] != provenance:
                    issue(path, "provenance", "provenance does not match the transformation rule.")
            for key, child in value.items():
                visit(child, path + "/" + key)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, path + "/" + str(index))

    visit(catalog, "")

    identities = [alias["value"] for flag in catalog["flags"] for alias in flag["aliases"]]
    if len(identities) != len(set(identities)):
        issue("/flags", "duplicate_identity", "Duplicate flag identity in command scope.")
    for index, flag in enumerate(catalog["flags"]):
        arity = flag["arity"]
        if arity is None:
            expected_takes_value = None
        elif arity["value"] in ("required", "optional"):
            expected_takes_value = True
        elif arity["value"] == "none":
            expected_takes_value = False
        else:
            expected_takes_value = None
        if flag["takes_value"] != expected_takes_value:
            issue(
                f"/flags/{index}/takes_value",
                "arity",
                "takes_value conflicts with the supported arity interpretation.",
            )
    return issues


def validate_catalog(catalog):
    """Return a catalog after schema and source-contract checks.

    Raise ValueError when structure, spans, hashes, or declared values disagree."""
    _catalog_validator().validate(catalog)
    issues = _catalog_contract_issues(catalog)
    if issues:
        raise ValueError(issues[0]["message"])
    return catalog
