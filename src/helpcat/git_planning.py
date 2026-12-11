"""Build and check the small Git recipe plan.

Model output stays untrusted until render checks it against saved help and user inputs."""

import re
from . import model_client
from .model_prompts import git_system_prompt
from .command_forms import form_from_page, form_help_notes
from .help_display import flag_evidence, describe_rule
from .invocations import plan_text
from .planning_context import QUOTED_VALUE, check_paths


RECIPES = {"add": {"-A": False}, "commit": {"-m": True}, "status": {"--short": False}, "log": {}}


GIT_STAGE_ALL = re.compile(
    r"\b(?:stage|add)\s+(?:everything|all|every\s+(?:change|file))"
    r"(?=$|[\s,;!?]|\.(?:\s|$))",
    re.I,
)


def capabilities(pages):
    """Find supported Git recipe options in the saved help pages."""
    result = {}
    for command, options in RECIPES.items():
        catalog = pages.get(f"git {command}", {}).get("catalog")
        if not catalog:
            continue
        documented = {}
        for flag, takes_value in options.items():
            evidence = flag_evidence(catalog, flag)
            if evidence:
                arity, excerpt, line = evidence
                if not takes_value or (arity or {}).get("value") == "required":
                    documented[flag] = (excerpt, line)
        result[command] = documented
    return result


def check_message(request, message):
    """Reject a model message that differs from the user's quoted message."""
    quotes = re.findall(r"""\bmessage\s*:?\s*(?:"([^"]*)"|'([^']*)')""", request, re.IGNORECASE)
    if quotes and (len(quotes) != 1 or message != (quotes[0][0] or quotes[0][1])):
        raise ValueError("model did not preserve the requested commit message")


def render(plan, supported, *, rules=None, request=None, pages=None):
    """Validate a Git recipe plan and return argv plus supporting help.

    Keep explicit filenames and messages unchanged. Staging all changes
    requires a clear request; exclusions cannot be represented by -A."""
    if not isinstance(plan, dict):
        raise ValueError("model plan must be an object")
    if set(plan) == {"question"}:
        return [], [f"Clarification needed — {plan_text(plan['question'])}"]
    steps = plan.get("steps")
    if set(plan) != {"steps"} or not isinstance(steps, list) or not 1 <= len(steps) <= 2:
        raise ValueError("expected one or two command steps")
    argv, notes = [], []
    sequence = []
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"command", "options", "paths"}:
            raise ValueError("invalid command step")
        command = plan_text(step["command"])
        sequence.append(command)
        options, paths = step["options"], step["paths"]
        if command not in supported or not isinstance(options, dict) or not isinstance(paths, list):
            raise ValueError("unsupported command or arguments")
        for rule in (rules or {}).get(command, ()):
            if len(options.keys() & set(rule["options"])) > 1:
                raise ValueError(describe_rule(f"git {command}", rule))
        if paths and command != "add":
            raise ValueError("only git add supports paths in this demo")
        if command == "add" and bool(paths) == ("-A" in options):
            raise ValueError("git add needs explicit paths or -A")
        if command == "add" and "-A" in options and request is not None:
            prose = QUOTED_VALUE.sub(" ", request)
            all_changes = GIT_STAGE_ALL.search(prose) or re.search(
                r"\b(?i:add)\s+(?:-A|--all)(?![\w./-])", prose
            )
            if not all_changes or re.search(r"\b(except|excluding|without|but not)\b", prose, re.I):
                raise ValueError("explicitly request staging all changes to use git add -A")
        if command == "commit" and "-m" not in options:
            raise ValueError("git commit needs a message")
        args = ["git", command]
        page = (pages or {}).get(f"git {command}")
        form = form_from_page(page) if page else None
        if form:
            notes.extend(form_help_notes(page, form))
        for flag, value in options.items():
            plan_text(flag)
            if flag not in supported[command]:
                raise ValueError(f"{flag} is unavailable for git {command}")
            args.append(flag)
            if RECIPES[command][flag]:
                value = plan_text(value)
                if request is not None and command == "commit" and flag == "-m":
                    check_message(request, value)
                args.append(value)
            elif value is not None:
                raise ValueError(f"{flag} takes no value")
            excerpt, line = supported[command][flag]
            notes.append(f"git {command} {flag} — “{excerpt}” (git {command} -h, line {line})")
        if paths:
            literals = [plan_text(path) for path in paths]
            if any(path.startswith(":") or any(c in path for c in "*?[") for path in literals):
                raise ValueError("use explicit paths without Git pathspec patterns")
            if request is not None:
                check_paths(request, literals)
            args.extend(["--", *literals])
        argv.append(args)
    if len(sequence) == 2 and sequence != ["add", "commit"]:
        raise ValueError("the only supported sequence is git add followed by git commit")
    return argv, notes


def propose(prompt, supported, port, *, cache_prompt=True):
    """Ask the local model for a constrained Git plan.

    The caller must pass its result to render before review or execution."""
    step = {
        "type": "object",
        "properties": {
            "command": {"enum": list(supported)},
            "options": {
                "type": "object",
                "properties": {
                    flag: {"type": "string" if takes_value else "null"}
                    for command, flags in supported.items()
                    for flag, takes_value in RECIPES[command].items()
                    if flag in flags
                },
                "additionalProperties": False,
            },
            "paths": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["command", "options", "paths"],
        "additionalProperties": False,
    }
    schema = {
        "oneOf": [
            {
                "type": "object",
                "properties": {
                    "steps": {"type": "array", "items": step, "minItems": 1, "maxItems": 2}
                },
                "required": ["steps"],
                "additionalProperties": False,
            },
            {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
                "additionalProperties": False,
            },
        ]
    }
    system = git_system_prompt(supported)
    return model_client.request_plan(prompt, system, schema, port, cache_prompt=cache_prompt)
