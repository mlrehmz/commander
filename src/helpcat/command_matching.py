"""Match a user request to documented forms and options.

Matching selects candidates. It does not prove that a command has the intended effect."""

import re
from .command_forms import form_from_page, terms


STOP_WORDS = set("a all an and be for from i in it of on that the then to when with".split())


def select_forms(request, pages, tool):
    """Rank supported forms for one tool and return at most seven candidates.

    Use request words, command paths, and descriptions. This is a fixed
    matching rule; the model does not search the catalog."""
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
    """Prefer one exact nested command phrase when the request names it."""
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
    """Build small model context from selected forms and matching options.

    Keep at most four ranked options per form. Descriptions are shortened
    for the prompt; the full saved page is still used for later checks."""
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
    """Bind a clear first/last count to one documented value option.

    Return an empty map when multiple help rows could fit."""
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
    """Return recognized action names in the order requested."""
    return [action for action, _ in action_clauses(request) if action]


def matches_action(action, path):
    """Check whether a command path covers one recognized action."""
    if action == "remove image":
        return path in ("docker image rm", "docker rmi")
    if action == "remove container":
        return path in ("docker container rm", "docker rm")
    leaf = "rm" if action in ("remove", "delete") else action
    return path.split()[-1] == leaf


def check_action_coverage(actions, steps):
    """Raise ValueError when a plan drops or reorders a requested action."""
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
