"""Read supported command forms from a saved help page.

These functions do not run commands. An unknown form returns None."""

from dataclasses import dataclass, replace
import re


SLOT = (
    r"(?:<[\w-]+(?: [\w-]+)*>|\{[\w-]+\}|[A-Za-z][A-Za-z0-9_-]*)"
    r"(?:\[:TAG(?:\|@DIGEST)?\])?"
)


POSITIONAL = re.compile(rf"\[({SLOT})\s*(\.\.\.)?\](\.\.\.)?|({SLOT})(\.\.\.)?")


OPTIONS = re.compile(r"^\[(?:options?|<options?>)(?:\s*\.\.\.)?\](?:\.\.\.)?(?=\s|$)", re.I)


REQUIRED_OPTIONS = re.compile(r"^options?\.\.\.(?=\s|$)", re.I)


OPTIONAL_FILE = re.compile(r"\[<?(?:input[-_])?files?(?:>)?(?:\s*\.\.\.)?\](?:\.\.\.)?\s*$", re.I)


DOCKER_OPTION = re.compile(
    r"^ {2,}(?:-[a-zA-Z0-9], )?(--[a-zA-Z0-9][\w-]*)"
    r"(?: ([a-zA-Z][\w.-]*(?:\[\])?))? {2,}(\S.*)$"
)


EXPLICIT_VALUE_OPTION = re.compile(
    r"^[ \t]{2,}(?:(-[a-zA-Z0-9]),\s+)?(--[a-zA-Z0-9][\w-]*)"
    r"(=| )(<[^<>\s]+>|(?:\[-\])?[A-Z][A-Z0-9_]*(?:\[\])?)"
    r"(?:[ \t]{2,}(\S.*))?$"
)


SWITCH_DECLARATION = re.compile(r"[ \t]{2,}(-[\w-]+(?:,\s+-[\w-]+)*)(?:[ \t]{2,}(\S.*))?")


@dataclass(frozen=True)
class Option:
    """One documented flag spelling and its value rule.

    line is one-based. attached requires --name=value as one argv item."""

    takes_value: bool
    description: str
    line: int
    attached: bool = False


@dataclass(frozen=True)
class Variant:
    """One usage form with operand limits and required selector flags.

    maximum=None permits more operands. Selectors choose this form."""

    usage: str
    minimum: int
    maximum: int | None
    selectors: frozenset[str]
    free_options: bool


@dataclass(frozen=True)
class Form:
    """A command path, its documented options, and its supported usage forms.

    Callers treat the option map as read-only. A plan must match one whole
    variant rather than mix parts of different usage rows."""

    path: tuple[str, ...]
    usage: str
    description: str
    options: dict[str, Option]
    minimum: int
    maximum: int | None
    variants: tuple[Variant, ...] = ()
    one_option: frozenset[str] = frozenset()


def docker_options(lines):
    """Read unambiguous Docker option rows and their wrapped descriptions."""
    result = {}
    ambiguous = set()
    options_section = False
    for index, line in enumerate(lines):
        if line.strip() == "Options:":
            options_section = True
            continue
        if line and not line[0].isspace():
            options_section = False
        if not options_section:
            continue
        match = DOCKER_OPTION.fullmatch(line)
        if match:
            name, metavar, description = match.groups()
            if name in result:
                ambiguous.add(name)
            for continuation in lines[index + 1 : index + 4]:
                if not re.match(r"^ {12,}\S", continuation) or continuation.lstrip().startswith(
                    "-"
                ):
                    break
                description += " " + continuation.strip()
            result[name] = Option(metavar is not None, description, index + 1)
    return {name: value for name, value in result.items() if name not in ambiguous}


def explicit_value_options(lines):
    """Read flags whose help shows an explicit value placeholder."""
    result = {}
    ambiguous = set()
    options_section = False
    for number, line in enumerate(lines, 1):
        if re.fullmatch(r"(?:[\w -]+ )?options:", line.strip(), re.I):
            options_section = True
            continue
        if re.fullmatch(
            r"mandatory arguments to long options are mandatory for short options too\.",
            line.strip(),
            re.I,
        ):
            options_section = True
            continue
        if line.strip().endswith(":"):
            options_section = False
        if options_section and (match := EXPLICIT_VALUE_OPTION.fullmatch(line)):
            short, long, separator, _metavar, description = match.groups()
            if not description and number < len(lines):
                continuation = lines[number]
                if continuation.startswith(" ") and not continuation.lstrip().startswith("-"):
                    description = continuation.strip()
            description = description or f"Value for {long}"
            for name in filter(None, (short, long)):
                if name in result:
                    ambiguous.add(name)
                result[name] = Option(True, description, number, name == long and separator == "=")
    return {name: value for name, value in result.items() if name not in ambiguous}


def explicit_switch_options(lines):
    """Read documented switches that take no value; omit repeated names."""
    result = {}
    ambiguous = set()
    section = False
    for number, line in enumerate(lines, 1):
        if re.fullmatch(r"(?:[\w -]+ )?options:", line.strip(), re.I):
            section = True
            continue
        if re.fullmatch(
            r"mandatory arguments to long options are mandatory for short options too\.",
            line.strip(),
            re.I,
        ):
            section = True
            continue
        if line.strip().endswith(":"):
            section = False
        if not section or not (match := SWITCH_DECLARATION.fullmatch(line)):
            continue
        description = match[2] or ""
        if not description and number < len(lines):
            continuation = lines[number]
            if continuation.startswith(" ") and not continuation.lstrip().startswith("-"):
                description = continuation.strip()
        for name in re.split(r",\s+", match[1]):
            if name in result:
                ambiguous.add(name)
            result[name] = Option(False, description, number)
    return {name: option for name, option in result.items() if name not in ambiguous}


def usage_rows(lines, prefix):
    """Read consecutive synopsis rows for this command path."""
    rows = []
    escaped = re.escape(prefix)
    for index, line in enumerate(lines):
        if not re.match(r"\s*usage:", line, re.I):
            continue
        for row in lines[index:]:
            match = re.match(rf"\s*(?:(?:usage|or):\s*)?({escaped})(?=\s|$)(.*)$", row, re.I)
            if not match:
                if re.match(r"^[ \t]+(?:\[|<|--|\()", row):
                    return []
                break
            rows.append((index + len(rows) + 1, match[1] + match[2]))
        break
    return rows


def parse_variant(usage, prefix):
    """Parse one supported usage row, or return None for unknown syntax."""
    rest = usage[len(prefix) :].lstrip()
    options_marker = OPTIONS.match(rest) or REQUIRED_OPTIONS.match(rest)
    if options_marker:
        rest = rest[options_marker.end() :].lstrip()
    selectors = {}
    while match := re.match(r"(--[\w-]+)(?:=([A-Z][A-Z0-9_]*|<[^<>]+>))?(?=\s|$)", rest):
        selectors[match[1]] = match[2] is not None
        rest = rest[match.end() :].lstrip()
    if rest == "[--]" or rest.startswith("[--] "):
        rest = rest[4:].lstrip()
    minimum = maximum = 0
    optional = variadic = False
    while rest:
        match = POSITIONAL.match(rest)
        if not match or variadic or (match.end() != len(rest) and not rest[match.end()].isspace()):
            return None
        label, inner_repeat, outer_repeat, required_label, required_repeat = match.groups()
        if required_label and (
            optional
            or required_label == "COMMAND"
            or (not required_label.isupper() and not required_label.startswith(("<", "{")))
        ):
            return None
        optional |= label is not None
        variadic = bool(inner_repeat or outer_repeat or required_repeat)
        minimum += required_label is not None
        maximum += 1
        rest = rest[match.end() :].lstrip()
    return (
        Variant(
            usage,
            minimum,
            None if variadic else maximum,
            frozenset(selectors),
            bool(options_marker),
        ),
        selectors,
        bool(options_marker),
    )


def form_from_page(page):
    """Build a form from saved help, or return None for unsupported usage.

    Use only explicit syntax and source text. Do not guess missing operands
    or option types from a model response."""
    catalog = page["catalog"]
    path = tuple(catalog["command_path"])
    if not path:
        return None
    lines = catalog["source"]["canonical_text"].splitlines()
    prefix = " ".join(path)
    rows = usage_rows(lines, prefix)
    if not rows:
        return None
    parsed = [
        (number, result) for number, usage in rows if (result := parse_variant(usage, prefix))
    ]
    if not parsed:
        return None
    variants = tuple(result[0] for _, result in parsed)
    required = [
        variant
        for variant in variants
        if REQUIRED_OPTIONS.match(variant.usage[len(prefix) :].lstrip())
    ]
    options = {}
    if any(result[2] for _, result in parsed):
        if path[0] == "docker":
            options = docker_options(lines)
        else:
            options = explicit_value_options(lines)
            options.update(explicit_switch_options(lines))
            for record in catalog["flags"]:
                desc, arity = record["description"], record["arity"]
                if not desc:
                    continue
                description = re.split(r"\n[ \t]*-{1,2}\w", desc["literal"], maxsplit=1)[0]
                for alias in record["aliases"]:
                    name = alias["value"]
                    line = alias["evidence"][0]["line"]
                    if arity is None:
                        declaration = SWITCH_DECLARATION.fullmatch(lines[line - 1])
                        if declaration and name in re.split(r",\s+", declaration[1]):
                            options.setdefault(name, Option(False, description, line))
                    elif arity["value"] == "required":
                        options.setdefault(
                            name,
                            Option(
                                True,
                                description,
                                line,
                                name.startswith("--") and f"{name}=" in lines[line - 1],
                            ),
                        )
    for number, (variant, selectors, _) in parsed:
        for name, attached in selectors.items():
            known = options.get(name)
            options[name] = Option(
                attached or bool(known and known.takes_value),
                known.description if known else f"Selects the usage form {variant.usage}",
                known.line if known else number,
                attached,
            )
    start, end = rows[0][0] - 1, rows[-1][0]
    description = next(
        (
            line.strip()
            for line in lines[:start] + lines[end:]
            if line and not line[0].isspace() and not line.rstrip().endswith(":")
        ),
        "",
    )
    minimum = min(variant.minimum for variant in variants)
    maxima = [variant.maximum for variant in variants]
    maximum = None if None in maxima else max(maxima)
    one_option = frozenset()
    if required:
        rule = re.search(r"^Use one, and only one of ([^.]+)\.", "\n".join(lines), re.I | re.M)
        if not rule or len(required) != len(variants):
            return None
        names = set(re.findall(r"-{1,2}[\w-]+", rule[1]))
        groups = [{alias["value"] for alias in record["aliases"]} for record in catalog["flags"]]
        if len(names) < 2 or not names <= options.keys():
            return None
        one_option = frozenset(
            alias for group in groups if names & group for alias in group if alias in options
        )
    return Form(
        path, variants[0].usage, description, options, minimum, maximum, variants, one_option
    )


def form_help_notes(page, form, *, usage=None):
    """Return command explanations copied from its indexed help page."""
    path = " ".join(form.path)
    lines = page["catalog"]["source"]["canonical_text"].splitlines()
    notes = []
    if form.description:
        line = next(
            (number for number, text in enumerate(lines, 1) if text.strip() == form.description),
            None,
        )
        source = f" (help line {line})" if line is not None else ""
        notes.append(f"{path} — {form.description}{source}")
    notes.append(f"{path} — usage: {usage or form.usage}")
    return notes


def stdin_form(form, page):
    """Use a documented form with no file operand."""
    variants = tuple(
        replace(variant, maximum=variant.minimum)
        for variant in form.variants
        if not variant.selectors and OPTIONAL_FILE.search(variant.usage)
    )
    if not variants:
        return None
    text = page["catalog"]["source"]["canonical_text"]
    sentences = re.split(r"(?<=[.!?])\s+|\n\s*\n", text)
    evidence = [
        sentence
        for sentence in sentences
        if re.search(r"\b(?:standard\s+input|stdin)\b", sentence, re.I)
        and re.search(
            r"\b(?:(?:no|without) (?:input )?files?|files? (?:is|are) (?:omitted|not specified)"
            r"|files?,\s+or\s+(?:standard\s+input|stdin))\b",
            sentence,
            re.I,
        )
        and not re.search(r"\b(?:never|not)\s+(?:read|use|accept)\b", sentence, re.I)
    ]
    if not evidence:
        return None
    selectors = set().union(*(variant.selectors for variant in form.variants))
    exceptions = set(
        re.findall(r"\b(?:but|except)\s+with\s+(-{1,2}[\w-]+)", " ".join(evidence), re.I)
    )
    excluded_lines = {form.options[name].line for name in exceptions if name in form.options}
    excluded_modes = {
        term
        for name, option in form.options.items()
        if name.startswith("--") and option.line in excluded_lines
        for term in terms(name)
    }
    for name, option in form.options.items():
        if option.line in excluded_lines or terms(name) & excluded_modes:
            selectors.add(name)
            selectors.update(re.findall(r"--[\w-]+", option.description))
    excluded_lines.update(form.options[name].line for name in selectors if name in form.options)
    return replace(
        form,
        usage=variants[0].usage,
        minimum=min(variant.minimum for variant in variants),
        maximum=max(variant.maximum for variant in variants),
        variants=variants,
        options={
            name: option
            for name, option in form.options.items()
            if name not in selectors and option.line not in excluded_lines
        },
    )


def terms(text):
    """Return lowercase word and number tokens used by request matching."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))
