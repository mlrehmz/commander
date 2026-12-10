"""Compile structured command plans from documented invocation forms."""

from dataclasses import dataclass, replace
import re

from .usage_rules import documented_conflicts

# Common usage atoms. Unknown or compound forms are left for future adapters.
SLOT = (
    r"(?:<[\w-]+(?: [\w-]+)*>|\{[\w-]+\}|[A-Za-z][A-Za-z0-9_-]*)"
    r"(?:\[:TAG(?:\|@DIGEST)?\])?"
)
POSITIONAL = re.compile(rf"\[({SLOT})\s*(\.\.\.)?\](\.\.\.)?|({SLOT})(\.\.\.)?")
OPTIONS = re.compile(r"^\[(?:options?|<options?>)(?:\s*\.\.\.)?\](?:\.\.\.)?(?=\s|$)", re.I)
REQUIRED_OPTIONS = re.compile(r"^options?\.\.\.(?=\s|$)", re.I)
STOP_WORDS = set("a all an and be for from i in it of on that the then to when with".split())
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
    takes_value: bool
    description: str
    line: int
    attached: bool = False


@dataclass(frozen=True)
class Variant:
    usage: str
    minimum: int
    maximum: int | None
    selectors: frozenset[str]
    free_options: bool


@dataclass(frozen=True)
class Form:
    path: tuple[str, ...]
    usage: str
    description: str
    options: dict[str, Option]
    minimum: int
    maximum: int | None
    variants: tuple[Variant, ...] = ()
    one_option: frozenset[str] = frozenset()


def docker_options(lines):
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
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def select_forms(request, pages, tool):
    words = terms(request)
    hints = set(words)
    for related in (
        {"rm", "remove", "delete", "cleanup", "clean"},
        {"ls", "ps", "list", "show"},
        {"pull", "download"},
        {"run", "launch", "execute"},
    ):
        if words & related:
            hints.update(related)
    scored = []
    for key, page in pages.items():
        if key != tool and not key.startswith(tool + " "):
            continue
        path_terms = terms(key[len(tool) :])
        if path_terms and not path_terms & hints:
            continue
        form = form_from_page(page)
        if form is None or key != " ".join(form.path):
            continue
        score = 6 * len(path_terms & hints) + 2 * len(terms(form.description) & hints)
        score += 5 * (form.path[-1] in hints)
        scored.append((-score, key, form))
    return {key: form for _, key, form in sorted(scored)[:7]}


def exact_phrase_forms(request, forms):
    prose = re.sub(r"(?<!\S)--[\w-]+(?:=\S+)?", " ", request.lower())
    prose = re.sub(r"\bdirector(?:y|ies)\b", "dir", prose)
    named = {}
    for path, form in forms.items():
        if len(form.path) < 3:
            continue
        phrase = r"\s+".join(re.escape(part) for part in form.path[1:])
        if re.search(rf"(?<![\w./-]){phrase}(?![\w./-])", prose):
            named[path] = form
    return named if len(named) == 1 else forms


def model_catalog(request, forms):
    words = terms(request) - (STOP_WORDS - {"all"})
    context = {}
    for path, form in forms.items():
        relevant = words - terms(path) - {"docker", "git", "hub", "image", "container"}
        if form.path[-1] == "run" and words & {"temporary", "remove", "delete", "cleanup"}:
            relevant.update(("rm", "automatically"))
        mode_flags = {}
        for name, option in form.options.items():
            if name.startswith(("--only-", "--invert-")):
                mode_flags[option.line] = name
        scored = []
        for name, option in form.options.items():
            mode = mode_flags.get(option.line)
            if (
                mode
                and "only" not in words
                and "invert" not in words
                and not words & {"exclude", "non", "not", "parts", "substring", "without"}
                and not re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", request)
            ):
                continue
            name_match = {
                word
                for word in terms(name)
                if word in relevant or (word.endswith("s") and word[:-1] in relevant)
            }
            score = 4 * len(name_match) + len(terms(option.description) & relevant)
            if score:
                scored.append((-score, name, option, name_match))
        context[path] = {
            "usage": form.usage,
            "meaning": form.description[:100],
            "options": {
                name: [option.takes_value, option.description[:64]]
                for _, name, option, match in sorted(
                    entry
                    for entry in scored
                    if not entry[3] or not any(entry[3] < other[3] for other in scored)
                )[:4]
            },
        }
        if len(form.variants) > 1:
            context[path]["forms"] = [variant.usage for variant in form.variants]
    return context


def explicit_options(request, form):
    """Bind option values written with a flag or its documented name."""
    result = {}
    pattern = r"""(?<!\S)(--[a-zA-Z0-9][\w-]*)(?:=|\s+)(?:"([^"]+)"|'([^']+)'|([^\s,;]+))"""
    for match in re.finditer(pattern, request):
        name = match[1]
        option = form.options.get(name)
        value = match[2] or match[3] or match[4]
        if option and option.takes_value and not value.startswith("-"):
            if name in result and result[name] != value:
                raise ValueError(f"multiple explicit values for {name}")
            result[name] = value
    for name, option in form.options.items():
        if not option.takes_value or not name.startswith("--") or name in result:
            continue
        label = r"[ -]+".join(map(re.escape, name[2:].split("-")))
        if name.endswith("s") and not name.endswith("ss"):
            label = label[:-1] + "s?"
        matches = {
            first or second or number
            for first, second, number in re.findall(
                rf"""\b(?:with|using|select)\s+(?:the\s+)?{label}\s+"""
                r"""(?:"([^"\n]+)"|'([^'\n]+)'|([0-9]+(?:[-,][0-9]+)*)(?=$|[\s,.!?]))""",
                request,
                re.I,
            )
        }
        if len(matches) > 1:
            raise ValueError(f"multiple explicit values for {name}")
        if matches:
            result[name] = matches.pop()
    return result


def inferred_options(request, form):
    match = re.search(
        r"\b(first|last)\s+(\d+)\s+(lines?|bytes?|characters?|words?|fields?)\b",
        request,
        re.I,
    )
    if match is None:
        return {}
    direction, amount, unit = match.groups()
    direction = direction.lower()
    unit = unit.lower().rstrip("s")
    candidates = {
        name: option
        for name, option in form.options.items()
        if option.takes_value
        and re.search(rf"\b{direction}\b", option.description, re.I)
        and re.search(rf"\b{unit}s?\b", option.description, re.I)
    }
    lines = {option.line for option in candidates.values()}
    if len(lines) != 1:
        return {}
    names = [name for name, option in candidates.items() if option.line in lines]
    selected = next((name for name in names if name.startswith("--")), names[0])
    return {selected: amount}


def action_clauses(request):
    """Find explicit action words at the start of instructions."""
    clauses = re.split(
        r"[.!?]\s+|\b(?:and then|then|and)\s+(?=(?:please\s+)?(?:pull|run|remove|delete|inspect)\b)",
        request.strip(),
        flags=re.I,
    )
    actions = []
    for clause in clauses:
        clause = clause.strip().rstrip(",")
        lower = clause.lower()
        action_text = re.sub(r"^(?:(?:docker|git)\s+)+", "", lower)
        match = re.match(r"(?:please\s+)?(pull|run|remove|delete|inspect)\b", action_text)
        if not match:
            actions.append((None, clause))
            continue
        action = match[1]
        if action in ("remove", "delete"):
            entity = re.search(r"\b(container|image)\b", action_text[match.end() :])
            if entity:
                action = f"remove {entity[1]}"
        actions.append((action, clause))
    return actions


def requested_actions(request):
    return [action for action, _ in action_clauses(request) if action]


def matches_action(action, path):
    if action == "remove image":
        return path in ("docker image rm", "docker rmi")
    if action == "remove container":
        return path in ("docker container rm", "docker rm")
    leaf = "rm" if action in ("remove", "delete") else action
    return path.split()[-1] == leaf


def check_action_coverage(actions, steps):
    position = 0
    last = None
    for action in actions:
        if (
            action == "remove container"
            and last is not None
            and last["path"].split()[-1] == "run"
            and "--rm" in last["options"]
            and all(step["path"].split()[-1] != "rm" for step in steps[position:])
        ):
            last = None
            continue
        for i in range(position, len(steps)):
            if matches_action(action, steps[i]["path"]):
                position = i + 1
                last = steps[i]
                break
        else:
            raise ValueError(f"model plan omitted the requested {action} action")


def argument(value, *, allow_dash=False):
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError("expected a nonempty printable argument")
    if not allow_dash and value.startswith("-") and value != "-":
        raise ValueError(
            "the model returned a positional argument starting with '-'; "
            "the indexed command form must document a '--' delimiter"
        )
    return value


def possible_variants(form, options):
    selectors = frozenset().union(*(variant.selectors for variant in form.variants))
    selected = options.keys() & selectors
    return [
        variant
        for variant in form.variants
        if selected <= variant.selectors
        and (variant.free_options or options.keys() <= variant.selectors)
    ]


def matching_variant(form, options, count):
    return next(
        (
            variant
            for variant in possible_variants(form, options)
            if variant.selectors <= options.keys()
            and count >= variant.minimum
            and (variant.maximum is None or count <= variant.maximum)
        ),
        None,
    )


def short_switch_cluster(value, form):
    if not value.startswith("-") or value.startswith("--") or value == "-":
        return ()
    flags = tuple(f"-{letter}" for letter in value[1:])
    if flags and all(name in form.options and not form.options[name].takes_value for name in flags):
        return flags
    return ()


def separate_switches(args, options, form):
    """Move documented switches out of the operand list."""
    operands, options = [], dict(options)
    for value in args:
        flags = ()
        if isinstance(value, str) and value.startswith("-") and value != "-":
            flags = (value,) if value in form.options else short_switch_cluster(value, form)
        if not flags:
            operands.append(value)
            continue
        for name in flags:
            if name in options:
                raise ValueError(f"duplicate option {name} for {' '.join(form.path)}")
            options[name] = None
    return operands, options


def collapse_option_aliases(options, catalog, path):
    """Keep one spelling when a plan repeats the same documented option."""
    for record in catalog.get("flags", []):
        aliases = [
            alias["value"] for alias in record.get("aliases", []) if alias["value"] in options
        ]
        if len(aliases) < 2:
            continue
        value = options[aliases[0]]
        if any(options[name] != value for name in aliases[1:]):
            spellings = ", ".join(aliases)
            raise ValueError(f"conflicting values for aliases {spellings} for {path}")
        canonical = next((name for name in aliases if name.startswith("--")), aliases[0])
        collapsed = {}
        inserted = False
        for name, option_value in options.items():
            if name in aliases:
                if not inserted:
                    collapsed[canonical] = value
                    inserted = True
            else:
                collapsed[name] = option_value
        options = collapsed
    return options


def compile_invocations(plan, pages, candidates, *, trailing_files=None):
    if not isinstance(plan, dict) or set(plan) != {"steps"}:
        raise ValueError("expected a structured command plan")
    steps = plan["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("expected one to six command steps")
    commands, notes = [], []
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"path", "options", "args"}:
            raise ValueError("invalid command step")
        path, options, args = step["path"], step["options"], step["args"]
        if not isinstance(path, str) or path not in candidates:
            raise ValueError("command was not offered for this request")
        form = candidates[path]
        if not isinstance(options, dict) or not isinstance(args, list):
            raise ValueError("invalid options or positional arguments")
        args, options = separate_switches(args, options, form)
        options = collapse_option_aliases(options, pages[path]["catalog"], path)
        if form.one_option and len(options.keys() & form.one_option) != 1:
            raise ValueError(f"{path} requires exactly one of {', '.join(sorted(form.one_option))}")
        if len(args) < form.minimum or (form.maximum is not None and len(args) > form.maximum):
            raise ValueError(f"argument count does not match {form.usage}")
        variant = matching_variant(form, options, len(args))
        if form.variants and variant is None:
            raise ValueError(f"options and arguments do not match a documented form for {path}")
        for rule in documented_conflicts(pages[path]["catalog"]):
            if len(options.keys() & set(rule["options"])) > 1:
                raise ValueError(f"conflicting options for {path}")
        argv = list(form.path)
        notes.extend(form_help_notes(pages[path], form, usage=variant.usage if variant else None))
        for name, value in options.items():
            option = form.options.get(name)
            if option is None:
                raise ValueError(f"undocumented option {name!r} for {path}")
            if option.takes_value:
                value = argument(value, allow_dash=True)
                argv.extend((f"{name}={value}",) if option.attached else (name, value))
            elif value is not None:
                raise ValueError(f"{name} takes no argument")
            else:
                argv.append(name)
            notes.append(f"{name} — {option.description} (help line {option.line})")
        args = list(map(argument, args))
        files = (trailing_files or {}).get(path)
        if files and files <= set(args):
            if variant is None or not OPTIONAL_FILE.search(variant.usage):
                raise ValueError(f"the selected usage form does not accept input files for {path}")
            operands = [value for value in args if value not in files]
            if len(operands) < variant.minimum:
                raise ValueError(f"input files cannot replace the required operands for {path}")
            args = operands + [value for value in args if value in files]
        argv.extend(args)
        commands.append(argv)
    return commands, notes
