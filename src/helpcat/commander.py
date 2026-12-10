"""Index installed help and print validated command suggestions."""

import argparse
from collections import Counter
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from .command_index import SAFE_COMMAND, import_help, index_explicit_help, index_tool
from .docker_lifecycle import execute_lifecycle, lifecycle_plan
from .engines import load_engine
from .invocations import (
    OPTIONAL_FILE,
    action_clauses,
    check_action_coverage,
    compile_invocations,
    exact_phrase_forms,
    explicit_options,
    inferred_options,
    form_from_page,
    form_help_notes,
    matches_action,
    model_catalog,
    possible_variants,
    requested_actions,
    select_forms,
    stdin_form,
    short_switch_cluster,
    terms,
)
from .terminal_progress import TerminalProgress
from .usage_rules import documented_conflicts

QUOTED_VALUE = re.compile(r"""(?<!\w)(?:"([^"\n]*)"|'([^'\n]*)')""")

# Each option is checked against the installed help before it is offered.
RECIPES = {"add": {"-A": False}, "commit": {"-m": True}, "status": {"--short": False}, "log": {}}
QUICK_REQUESTS = {
    ("git", "show a short git status"): ("git status", "--short"),
    ("git", "show git status in short form"): ("git status", "--short"),
    ("docker", "list running containers"): ("docker container ls", None),
    ("docker", "list all containers"): ("docker container ls", "--all"),
    ("docker", "list all docker containers"): ("docker container ls", "--all"),
}


def progress(message, *, color="36"):
    TerminalProgress().message(message, color=color)


def flag_evidence(catalog, spelling):
    matches = [
        record
        for record in catalog["flags"]
        if spelling in {alias["value"] for alias in record["aliases"]} and record["description"]
    ]
    if len(matches) != 1:
        return None
    record = matches[0]
    description = record["description"]
    return record["arity"], description["literal"], description["evidence"][0]["line"]


def capabilities(pages):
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


def atom(value):
    if not isinstance(value, str) or not value.strip() or any(not c.isprintable() for c in value):
        raise ValueError("expected a nonempty printable argument")
    return value


def page_rules(page):
    if "usage_rules" in page:
        return page["usage_rules"]
    return documented_conflicts(page["catalog"])


def describe_rule(path, rule):
    evidence = rule["evidence"]
    options = ", ".join(rule["options"])
    return (
        f"Choose at most one of {options} "
        f"({path} -h, line {evidence['line']}: {evidence['literal']})"
    )


def explain_flag(pages, path, flag):
    page = pages.get(path)
    if not page:
        raise ValueError(f"no indexed help page for {path}")
    found = flag_evidence(page["catalog"], flag)
    if found:
        _, excerpt, line = found
    else:
        form = form_from_page(page)
        option = form.options.get(flag) if form is not None else None
        if option is None:
            raise ValueError(f"no unambiguous help for {flag} in {path}")
        excerpt, line = option.description, option.line
    tool = path.split()[0]
    if tool == "git":
        help_source = f"{path} -h"
    elif tool == "docker":
        help_source = "docker help" + path[6:]
    else:
        help_source = f"indexed help for {path}"
    return f"{path} {flag} — “{excerpt}” ({help_source}, line {line})"


def quick_suggestion(tool, prompt, pages):
    request = " ".join(prompt.lower().split()).removesuffix(".")
    recipe = QUICK_REQUESTS.get((tool, request))
    if recipe is None:
        return None
    path, flag = recipe
    if path not in pages:
        return None
    form = form_from_page(pages[path])
    if form is None:
        return None
    notes = form_help_notes(pages[path], form)
    if flag is None:
        return path, notes
    try:
        notes.append(explain_flag(pages, path, flag))
    except ValueError:
        return None
    return f"{path} {flag}", notes


def literal_count(request, value):
    matcher = rf"""(?<![^\s"'`“]){re.escape(value)}(?=$|[\s"'`”]|[,.!?](?=\s|$))"""
    return sum(1 for _ in re.finditer(matcher, request))


def sed_replacement(request):
    match = re.search(
        r"\breplace\s+(?:every|all)\s+occurrences?\s+of\s+([\w.-]+)\s+"
        r"with\s+([\w.-]+)\s+in\s+(?:the\s+file\s+)?([\w./-]+)",
        QUOTED_VALUE.sub(" ", request),
        re.I,
    )
    if match is None:
        return None
    old, new, _ = match.groups()

    def escape(value):
        return value.replace("\\", r"\\").replace("/", r"\/")

    replacement = escape(new).replace("&", r"\&")
    return f"s/{escape(old)}/{replacement}/g"


def check_paths(request, paths):
    for path, uses in Counter(paths).items():
        mentions = literal_count(request, path)
        if not mentions:
            raise ValueError(f"model suggested a path absent from the request: {path}")
        if uses > mentions:
            raise ValueError(f"model repeated an input beyond what the request supplied: {path}")


def check_message(request, message):
    quotes = re.findall(r"""\bmessage\s*:?\s*(?:"([^"]*)"|'([^']*)')""", request, re.IGNORECASE)
    if quotes and (len(quotes) != 1 or message != (quotes[0][0] or quotes[0][1])):
        raise ValueError("model did not preserve the requested commit message")


def render(plan, supported, *, rules=None, request=None, pages=None):
    if not isinstance(plan, dict):
        raise ValueError("model plan must be an object")
    if set(plan) == {"question"}:
        return [], [f"Clarification needed — {atom(plan['question'])}"]
    steps = plan.get("steps")
    if set(plan) != {"steps"} or not isinstance(steps, list) or not 1 <= len(steps) <= 2:
        raise ValueError("expected one or two command steps")
    argv, notes = [], []
    sequence = []
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"command", "options", "paths"}:
            raise ValueError("invalid command step")
        command = atom(step["command"])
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
        if command == "commit" and "-m" not in options:
            raise ValueError("git commit needs a message")
        args = ["git", command]
        page = (pages or {}).get(f"git {command}")
        form = form_from_page(page) if page else None
        if form:
            notes.extend(form_help_notes(page, form))
        for flag, value in options.items():
            atom(flag)
            if flag not in supported[command]:
                raise ValueError(f"{flag} is unavailable for git {command}")
            args.append(flag)
            if RECIPES[command][flag]:
                value = atom(value)
                if value.startswith("-"):
                    raise ValueError("flag-like option value is unsupported")
                if request is not None and command == "commit" and flag == "-m":
                    check_message(request, value)
                args.append(value)
            elif value is not None:
                raise ValueError(f"{flag} takes no value")
            excerpt, line = supported[command][flag]
            notes.append(f"git {command} {flag} — “{excerpt}” (git {command} -h, line {line})")
        if paths:
            literals = [atom(path) for path in paths]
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
    system = (
        "Return a JSON plan using only catalog commands and flags. "
        'Short status: {"steps":[{"command":"status","options":{"--short":null},"paths":[]}]}. '
        "Use one step, or two steps for add followed by commit. "
        "For add, copy each requested filename into paths. "
        "For commit, copy the requested message into options under -m. "
        "Use null for valueless flags and empty paths for other commands. "
        "Use -A only for an explicit request to stage everything, with no paths. "
        'For unclear requests ask a specific question, e.g. {"question":"Which file should I stage?"}. '
        "Catalog: "
        + json.dumps(
            {
                cmd: {flag: info[0] for flag, info in options.items()}
                for cmd, options in supported.items()
            }
        )
    )
    return request_plan(prompt, system, schema, port, cache_prompt=cache_prompt)


def request_plan(prompt, system, schema, port, *, cache_prompt):
    body = json.dumps(
        {
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "max_tokens": 384,
            "cache_prompt": cache_prompt,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "command_plan", "schema": schema},
            },
        }
    ).encode()
    connection = HTTPConnection("127.0.0.1", port, timeout=45)
    try:
        connection.request(
            "POST", "/v1/chat/completions", body, headers={"Content-Type": "application/json"}
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise ValueError(f"local model server returned HTTP {response.status}")
            raw = response.read(65537)
    except (OSError, HTTPException) as exc:
        raise ValueError(
            "local model unavailable. Start the CPU Inference Lab server and check --port"
        ) from exc
    finally:
        connection.close()
    try:
        if len(raw) > 65536:
            raise ValueError("response too large")
        result = json.loads(raw)
        return json.loads(result["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("the local model did not return a JSON plan") from exc


@dataclass
class InvocationChoices:
    request: str
    forms: dict
    bindings: dict
    context: dict
    specs: dict
    required_args: dict
    generated_args: dict
    trailing_files: dict


def invocation_choices(request, forms, *, bind=True, piped_input=False):
    if not forms:
        raise ValueError("no documented invocation form matched the request")
    bound_forms = {}
    if bind:
        for path, form in forms.items():
            values = explicit_options(request, form)
            inferred = inferred_options(request, form)
            for name, value in inferred.items():
                if name in values and values[name] != value:
                    raise ValueError(f"conflicting requested values for {name}")
                values[name] = value
            bound_forms[path] = values
    explicit_names = {name for values in bound_forms.values() for name in values}
    if explicit_names:
        forms = {
            path: form for path, form in forms.items() if bound_forms[path].keys() == explicit_names
        }
        if not forms:
            raise ValueError("no single documented command accepts the requested options")
    # Quoted values are copied as written. A sentence-ending dot is punctuation.
    unquoted = re.sub(r"\.(?=\s|$)", " ", QUOTED_VALUE.sub(" ", request))
    literals = sorted(
        {double or single for double, single in QUOTED_VALUE.findall(request) if double or single}
        | set(
            re.findall(
                r"(?<![\w./:-])(?:/[\w.-]+(?:/[\w.-]+)*|[\w.-]+(?:/[\w.-]+)+(?::[\w.-]+)?"
                r"|[\w.-]+:[\w.-]+|[\w-]+(?:\.[\w-]+)+)"
                r"(?![\w./:-])",
                unquoted,
            )
        )
    )
    generated_args = {}
    for path in forms:
        script = sed_replacement(request) if path == "sed" else None
        if script:
            generated_args[path] = {script}
            literals.append(script)
    literals = sorted(set(literals))
    if explicit_names:
        option_only = set.intersection(
            *(
                {
                    value
                    for value in bound_forms[path].values()
                    if literal_count(request, value) <= 1
                }
                for path in forms
            )
        )
        literals = [value for value in literals if value not in option_only]
    vocabulary = unquoted
    if literals:
        terms_pattern = "|".join(map(re.escape, sorted(literals, key=len, reverse=True)))
        vocabulary = re.sub(rf"(?<![\w./-])(?:{terms_pattern})(?![\w/-])", " ", vocabulary)
    context = model_catalog(vocabulary, forms)
    vocabulary_words = terms(vocabulary)
    for path, form in forms.items():
        bindings = bound_forms.get(path, {})
        bound_lines = {form.options[name].line for name in bindings}
        bound_words = set().union(*(terms(name) for name in bindings))
        for name in list(context[path]["options"]):
            names = terms(name)
            qualifiers = names - bound_words
            if name not in bindings and (
                form.options[name].line in bound_lines
                or (
                    form.options[name].takes_value
                    and names & bound_words
                    and qualifiers
                    and not qualifiers & vocabulary_words
                )
            ):
                del context[path]["options"][name]
        for name in bindings:
            context[path]["options"][name] = [True, form.options[name].description[:64]]
    item = {"enum": literals} if literals else {"type": "string"}
    literal_limit = sum(literal_count(request, value) for value in literals)
    step_forms = {}
    required_args = {}
    trailing_files = {}
    for path, form in forms.items():
        bindings = bound_forms.get(path, {})
        variants = possible_variants(form, bindings)
        if form.variants and not variants:
            raise ValueError(f"options do not match a documented form for {path}")
        minimum = min((variant.minimum for variant in variants), default=form.minimum)
        maxima = [variant.maximum for variant in variants]
        maximum = None if None in maxima else max(maxima, default=form.maximum)
        file_variants = [variant for variant in variants if OPTIONAL_FILE.search(variant.usage)]
        if file_variants:
            files = {
                value
                for value in literals
                if re.search(
                    rf"""\b(?:from|in|on|encode|decode|read|format|convert)\s+"""
                    rf"""(?:the file\s+)?["']?{re.escape(value)}(?=$|[\s"'.,!?])""",
                    request,
                    re.I,
                )
            }
            if files and piped_input:
                raise ValueError("a pipe receiver must use standard input instead of a named file")
            if files and (maximum is None or minimum + len(files) <= maximum):
                minimum += len(files)
                required_args[path] = files
                trailing_files[path] = files
                selectors = set().union(*(variant.selectors for variant in variants))
                file_selectors = set().union(*(variant.selectors for variant in file_variants))
                for name in selectors - file_selectors:
                    context[path]["options"].pop(name, None)
                context[path]["usage"] = file_variants[0].usage
                if len(form.variants) > 1:
                    context[path]["forms"] = [variant.usage for variant in file_variants]
        if path in generated_args:
            required_args[path] = required_args.get(path, set()) | generated_args[path]
        args_schema = {"type": "array", "items": item, "minItems": minimum}
        if maximum is not None:
            args_schema["maxItems"] = maximum
        if literal_limit and literal_limit >= minimum:
            args_schema["maxItems"] = min(literal_limit, args_schema.get("maxItems", literal_limit))
        option_properties = {
            name: (
                {"const": bindings[name]}
                if name in bindings
                else {"type": "string" if option.takes_value else "null"}
            )
            for name, option in form.options.items()
            if name in context[path]["options"]
        }
        options_schema = {
            "type": "object",
            "properties": option_properties,
            "required": list(bindings),
            "additionalProperties": False,
        }
        if form.one_option:
            modes = bindings.keys() & form.one_option or option_properties.keys() & form.one_option
            if not modes or len(bindings.keys() & form.one_option) > 1:
                raise ValueError(f"{path} needs exactly one documented selection mode")
            options_schema = {
                "oneOf": [
                    {
                        **options_schema,
                        "properties": {
                            name: spec
                            for name, spec in option_properties.items()
                            if name == mode or name not in form.one_option
                        },
                        "required": sorted(bindings.keys() | {mode}),
                    }
                    for mode in sorted(modes)
                ]
            }
        step_forms[path] = {
            "type": "object",
            "properties": {
                "path": {"const": path},
                "args": args_schema,
                "options": options_schema,
            },
            "required": ["path", "args", "options"],
            "additionalProperties": False,
        }
    return InvocationChoices(
        request,
        forms,
        bound_forms,
        context,
        step_forms,
        required_args,
        generated_args,
        trailing_files,
    )


def catalog_preview(request, pages, tool, port, *, cache_prompt, ordered=(), links=(), run=False):
    progress("Searching indexed help for matching command forms")
    prose = QUOTED_VALUE.sub(" ", request)
    if re.search(r"\b(if|unless|otherwise)\b", prose, re.I):
        raise ValueError("conditional workflows need a state check; no command was produced")

    slots = {}
    clauses = action_clauses(request) if tool == "docker" and not ordered else []
    actions = requested_actions(request) if clauses else []
    if ordered:
        for position, (clause, name) in enumerate(ordered, 1):
            forms = exact_phrase_forms(clause, select_forms(clause, pages, name))
            if not forms:
                raise ValueError(f"no documented invocation form matched step {position}: {clause}")
            piped_input = position > 1 and links[position - 2] == "|"
            if piped_input:
                requested_flags = set(
                    re.findall(
                        r"(?<!\S)(?:--[\w-]+|-[a-zA-Z0-9])(?=\s|[=,.;!?]|$)",
                        QUOTED_VALUE.sub(" ", clause),
                    )
                )
                forms = {
                    path: sink
                    for path, form in forms.items()
                    if (sink := stdin_form(form, pages[path])) is not None
                    and requested_flags <= sink.options.keys()
                }
                if not forms:
                    raise ValueError(f"step {position} has no documented standard input form")
            slots[f"step_{position}"] = (
                clause,
                invocation_choices(clause, forms, piped_input=piped_input),
            )
    elif 2 <= len(clauses) <= 6 and all(action for action, _ in clauses):
        for position, (action, clause) in enumerate(clauses, 1):
            forms = {
                path: form
                for path, form in select_forms(clause, pages, tool).items()
                if matches_action(action, path)
            }
            if not forms:
                slots.clear()
                break
            slots[f"step_{position}"] = (clause, invocation_choices(request, forms, bind=False))

    if slots:
        groups = [choices for _, choices in slots.values()]
    else:
        if len(clauses) > 1 or workflow_parts(request)[1]:
            raise ValueError("could not assign a documented command to every requested step")
        forms = exact_phrase_forms(request, select_forms(request, pages, tool))
        groups = [invocation_choices(request, forms)]
    steps_schema = {
        "type": "array",
        "items": {"oneOf": list(groups[0].specs.values())},
        "maxItems": 1,
    }
    catalog_context = groups[0].context
    example = '{"steps":[{"path":"tool action","args":["input"],"options":{}}],"question":""}'
    if slots:
        steps_schema = {
            "type": "object",
            "properties": {
                key: {"oneOf": list(choices.specs.values())} for key, (_, choices) in slots.items()
            },
            "required": list(slots),
            "additionalProperties": False,
        }
        catalog_context = {
            key: {"instruction": clause, "catalog": choices.context}
            for key, (clause, choices) in slots.items()
        }
        example = json.dumps(
            {
                "steps": {
                    key: {"path": "tool action", "args": ["input"], "options": {}} for key in slots
                },
                "question": "",
            },
            separators=(",", ":"),
        )
    schema = {
        "type": "object",
        "properties": {
            "steps": steps_schema,
            "question": {"type": "string", "maxLength": 100},
        },
        "required": ["steps", "question"],
        "additionalProperties": False,
    }
    if ordered:
        system = (
            "Return JSON. Map step_1, step_2, etc. to the instructions in order. "
            "Use the catalog path, exact inputs, and only the requested options. "
            "A switch maps to null. Include every named input file for its step. "
            "Leave question empty for a complete plan. Catalog: "
            + json.dumps(
                {key: choices.context for key, (_, choices) in slots.items()}, separators=(",", ":")
            )
        )
    else:
        generated_script_note = (
            "Use the supplied sed substitution expression and keep it before input files. "
            if any(choices.generated_args for choices in groups)
            else ""
        )
        system = (
            "Return JSON, not prose. For a clear request fill steps, in order, and leave question empty. "
            f"Example shape: {example}. "
            "Use the full catalog key as path. Copy input values verbatim. "
            "Options map flag names to null for switches or to the user-supplied string value. "
            "Include any option needed for the requested output format or mode. "
            "Leave unrelated options out and include every input file requested for each step. "
            + generated_script_note
            + "Use a documented switch that handles cleanup as part of an operation when available. "
            "If information is missing, use empty steps and ask one short question. "
            "Your plan must cover the requested actions in order: "
            + ", ".join(actions)
            + ". Catalog: "
            + json.dumps(catalog_context, separators=(",", ":"))
        )
    form_count = sum(len(choices.forms) for choices in groups)
    progress(f"Found {form_count} documented command form(s); preparing a constrained plan")
    with TerminalProgress().waiting(f"Planning from {form_count} indexed command form(s)"):
        plan = request_plan(request, system, schema, port, cache_prompt=cache_prompt)
    if not isinstance(plan, dict) or set(plan) != {"steps", "question"}:
        raise ValueError("model response was not a command plan")
    if not plan["steps"]:
        print(f"Clarification needed — {atom(plan['question'])}")
        return 1
    if plan["question"] != "":
        raise ValueError("model returned both command steps and a question")
    steps = plan["steps"]
    if slots:
        if not isinstance(steps, dict) or steps.keys() != slots.keys():
            raise ValueError("model plan omitted an instruction")
        steps = [steps[key] for key in slots]
    elif not isinstance(steps, list) or len(steps) != 1:
        raise ValueError("expected one command for a request without recognized ordered steps")
    commands, notes = [], []
    progress("Checking proposed arguments and options against indexed help")
    for position, (step, choices) in enumerate(zip(steps, groups, strict=True)):
        piped_input = position > 0 and bool(links) and links[position - 1] == "|"
        try:
            valid, explanations = compile_invocations(
                {"steps": [step]}, pages, choices.forms, trailing_files=choices.trailing_files
            )
        except ValueError as exc:
            if piped_input:
                raise ValueError(
                    f"invalid standard input command for step {position + 1}: {exc}"
                ) from exc
            raise
        path = step["path"]
        options = step["options"]
        bindings = choices.bindings.get(path, {})
        if any(name not in options or options[name] != value for name, value in bindings.items()):
            raise ValueError("model did not preserve the explicitly supplied options")
        check_paths(
            choices.request,
            [
                arg
                for arg in step["args"]
                if arg not in choices.generated_args.get(path, set())
                and arg not in choices.forms[path].options
                and not short_switch_cluster(arg, choices.forms[path])
            ],
        )
        if len(step["args"]) < choices.specs[path]["properties"]["args"][
            "minItems"
        ] or not choices.required_args.get(path, set()).issubset(step["args"]):
            raise ValueError("model omitted the requested input")
        for name, value in options.items():
            if name not in choices.context[path]["options"]:
                raise ValueError(f"option {name} was not offered for this request")
            if value is not None and bindings.get(name) != value:
                check_paths(choices.request, [value])
        commands.extend(valid)
        if piped_input:
            notes.append(
                f"Step {position + 1} reads the previous command's output on standard input."
            )
        notes.extend(explanations)
    check_action_coverage(actions, steps)
    progress("Command validated against indexed help; ready for review", color="32")
    shell = shlex.join(commands[0])
    for link, command in zip(links or ("&&",) * (len(commands) - 1), commands[1:], strict=True):
        shell += f" {link} {shlex.join(command)}"
    print(shell)
    for note in notes:
        print(f"  {note}")
    if run and confirm_run():
        return subprocess.run(shell, shell=True, check=False).returncode
    return 0


def run_quick_suggestion(tool, command):
    argv = tuple(shlex.split(command))
    allowed = {
        (*shlex.split(candidate), *((flag,) if flag else ()))
        for (candidate_tool, _), (candidate, flag) in QUICK_REQUESTS.items()
        if candidate_tool == tool
    }
    if argv not in allowed:
        raise ValueError(f"quick execution is not supported for {tool} {command}")
    if not confirm_run():
        return 0
    return subprocess.run(list(argv), check=False).returncode


def confirm_run():
    if not sys.stdin.isatty():
        raise ValueError("running a suggestion requires confirmation in an interactive terminal")
    try:
        answer = input("Run this command? [y/N] ").strip().casefold()
    except EOFError:
        answer = ""
    if answer not in ("y", "yes"):
        progress("Cancelled", color="33")
        return False
    return True


def show_lifecycle(plan, *, run, prog, request):
    print(f"Docker workflow for {plan.image}")
    print(f"  1. Check local image: {shlex.join(plan.inspect)}")
    pull_label = "If absent" if plan.cleanup else "Pull"
    print(f"  2. {pull_label}: {shlex.join(plan.pull)}")
    print(f"  3. Run the resolved image in a temporary container: {shlex.join(plan.run)}")
    if plan.remove:
        print(
            f"  4. Only if this run pulled it and the tag is unchanged: {shlex.join(plan.remove)}"
        )
    print("  The container is removed when it exits.")
    if plan.cleanup:
        print("  An existing image is reused and kept.")
    for note in plan.notes:
        print(f"  {note}")
    if not run:
        print(f"To review and run: {shlex.join([prog, 'run', request])}")
        return 0
    return execute_lifecycle(plan, progress) if confirm_run() else 0


WORKFLOW_LINK = re.compile(
    r"(?<![\w./-])(?:(?:and\s+)?(?:then\s+)?"
    r"pipe\s+(?:its|the)\s+(?:(?:decoded|resulting)\s+)?(?:output|result)\s+"
    r"(?:into|to|through)|(?P<then>(?:and\s+)?then))(?=\s)",
    re.I,
)


def workflow_parts(request):
    prose = QUOTED_VALUE.sub(lambda match: " " * len(match[0]), request)
    separators = list(WORKFLOW_LINK.finditer(prose))
    if not separators:
        return [], []
    clauses, start = [], 0
    for separator in separators:
        clauses.append(request[start : separator.start()].strip(" ,;\t"))
        start = separator.end()
    links = ["&&" if separator["then"] else "|" for separator in separators]
    return [*clauses, request[start:].strip()], links


def named_tools(request, known):
    prose = QUOTED_VALUE.sub(" ", request).lower().strip().removesuffix(".")
    return {
        tool
        for tool in known
        if re.fullmatch(SAFE_COMMAND, tool)
        and re.search(rf"(?<![\w/.-]){re.escape(tool.lower())}(?![\w/.-])", prose)
    }


def infer_tool(request, known, directory):
    phrase = " ".join(request.lower().split()).removesuffix(".")
    words = set(phrase.split())
    named = named_tools(request, known)
    if len(named) > 1:
        raise ValueError("the request names multiple indexed tools; choose one with :: --tool")
    if named:
        return named.pop()
    ranks = []
    for tool in known:
        target = directory / f"{tool}.json"
        if not target.is_file():
            continue
        pages = json.loads(target.read_text(encoding="utf-8")).get("pages", {})
        forms = select_forms(request, pages, tool)
        for path, form in forms.items():
            overlap = len(terms(request) & terms(form.description))
            path_overlap = len(terms(request) & terms(" ".join(form.path[1:])))
            score = 2 * overlap + 6 * path_overlap
            if form.path[-1] in terms(request):
                score += 5
            ranks.append((score, tool))
    ranked = sorted(((score, tool) for score, tool in ranks if score > 0), reverse=True)
    if ranked and ranked[0][0] >= 3:
        best = ranked[0][0]
        matches = {tool for score, tool in ranked if score == best}
        if len(matches) == 1:
            return matches.pop()
        raise ValueError("the request could match several indexed tools; choose one with :: --tool")
    if (
        ("docker", phrase) in QUICK_REQUESTS
        or "docker.io/" in phrase
        or ("git" not in words and phrase.startswith("pull "))
    ):
        return "docker"
    return "git"


def main(argv=None):
    prog = "cmd" if Path(sys.argv[0]).name == "cmd" else "commander"
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Build help-validated terminal commands from plain language and explain options.",
        epilog=(
            f'Quick start: run `{prog} index docker`, then `{prog} "List all containers"`. '
            "Review the command and type y to run it."
        ),
    )
    default = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    parser.add_argument("--catalog", type=Path)
    commands = parser.add_subparsers(dest="operation", required=True)
    builtins = ("git", "docker")
    index = commands.add_parser("index", help="index help from an installed CLI")
    index.add_argument("tool")
    index.add_argument("path", nargs="*", metavar="SUBCOMMAND")
    index.add_argument(
        "--help-file", type=Path, help="add a captured help page to the tool catalog"
    )
    index.add_argument("--jobs", type=int, choices=range(1, 9), default=4, metavar="N")
    rules = commands.add_parser("rules", help="show documented option conflicts")
    rules.add_argument("path", nargs="+", metavar="COMMAND")
    explain = commands.add_parser("explain", help="explain one option from the saved help")
    explain.add_argument("path", nargs="+", metavar="COMMAND")
    explain.add_argument("--flag", required=True)
    ask = commands.add_parser("::", help="suggest, explain, and confirm a command")
    ask.add_argument("--tool", metavar="NAME")
    ask.add_argument("--port", type=int, choices=range(1, 65536), metavar="PORT", default=8080)
    ask.add_argument("--no-prompt-cache", action="store_true", help="request no prompt reuse")
    ask.add_argument("--preview", action="store_true", help="show the command without running it")
    ask.add_argument("request")
    run = commands.add_parser("run", help="suggest, explain, and confirm an indexed command")
    run.add_argument("--tool", metavar="NAME")
    run.add_argument("--port", type=int, choices=range(1, 65536), metavar="PORT", default=8080)
    run.add_argument("--no-prompt-cache", action="store_true", help="request no prompt reuse")
    run.add_argument("request")
    argv = list(sys.argv[1:] if argv is None else argv)
    offset = 2 if len(argv) >= 2 and argv[0] == "--catalog" else 0
    if offset == 0 and argv and argv[0].startswith("--catalog="):
        offset = 1
    tail = argv[offset:]
    if len(tail) == 1 and not tail[0].startswith("-") and tail[0] not in commands.choices:
        argv.insert(offset, "::")
    args = parser.parse_args(argv)
    try:
        should_run = args.operation == "run" or (args.operation == "::" and not args.preview)
        directory = default / "commander"
        known = {"git", "docker", *(path.stem for path in directory.glob("*.json"))}
        if args.catalog:
            known.add(args.catalog.stem)
        if args.operation == "::":
            if args.tool:
                known.add(args.tool)
            clauses, links = workflow_parts(args.request)
            named = [named_tools(clause, known) for clause in clauses]
            if "|" in links and not all(len(names) == 1 for names in named):
                raise ValueError("name one indexed tool in each step of the pipeline")
            if clauses and all(len(names) == 1 for names in named):
                ordered = [
                    (clause, names.pop()) for clause, names in zip(clauses, named, strict=True)
                ]
                tools = {name for _, name in ordered}
                if args.tool and tools != {args.tool}:
                    raise ValueError("ordered request names tools outside the --tool selection")
                if tools != {"docker"} or "|" in links:
                    if len(ordered) > 6:
                        raise ValueError("ordered requests support up to six steps")
                    pages = {}
                    for name in sorted(tools):
                        target = args.catalog or directory / f"{name}.json"
                        if not target.is_file():
                            raise ValueError(f"no catalog yet. Run commander index {name}")
                        pages.update(json.loads(target.read_text(encoding="utf-8"))["pages"])
                    return catalog_preview(
                        args.request,
                        pages,
                        None,
                        args.port,
                        cache_prompt=not args.no_prompt_cache,
                        ordered=ordered,
                        links=links,
                        run=should_run,
                    )
        if args.operation in ("explain", "rules"):
            tool = args.path[0]
        elif args.operation == "run":
            tool = args.tool or infer_tool(args.request, known, directory)
        elif args.operation == "::" and args.tool is None:
            tool = infer_tool(args.request, known, directory)
        else:
            tool = args.tool
        if not re.fullmatch(SAFE_COMMAND, tool):
            raise ValueError("invalid tool name")
        target = args.catalog or default / "commander" / f"{tool}.json"
        if args.operation == "index":
            path = (tool, *args.path)
            if not all(re.fullmatch(SAFE_COMMAND, part) for part in path):
                raise ValueError("invalid command path")
            if args.help_file is not None:
                import_help(path, args.help_file, load_engine(), target)
                return 0
            executable = shutil.which(tool)
            if not executable:
                raise ValueError(f"{tool} is not installed or is missing from PATH")
            executable = str(Path(executable).absolute())
            engine = load_engine()
            if tool in builtins and not args.path:
                index_tool(tool, executable, engine, target, jobs=args.jobs)
            else:
                index_explicit_help(path, executable, engine, target)
        else:
            if not target.is_file():
                raise ValueError(f"no catalog yet. Run commander index {tool}")
            snapshot = json.loads(target.read_text(encoding="utf-8"))
            pages = snapshot["pages"]
            if args.operation == "explain":
                print(explain_flag(pages, " ".join(args.path), args.flag))
                return 0
            if args.operation == "rules":
                path = " ".join(args.path)
                if path not in pages:
                    raise ValueError(f"no indexed help page for {path}")
                documented = page_rules(pages[path])
                for rule in documented:
                    print(describe_rule(path, rule))
                if not documented:
                    print(f"No supported option conflicts extracted for {path}.")
                return 0
            quick = quick_suggestion(tool, args.request, pages)
            if quick is not None:
                command, explanations = quick
                print(command)
                for explanation in explanations:
                    print(f"  {explanation}")
                return run_quick_suggestion(tool, command) if should_run else 0
            if tool == "docker" and (plan := lifecycle_plan(args.request, pages)):
                return show_lifecycle(plan, run=should_run, prog=prog, request=args.request)
            if tool != "git":
                return catalog_preview(
                    args.request,
                    pages,
                    tool,
                    args.port,
                    cache_prompt=not args.no_prompt_cache,
                    run=should_run,
                )
            explicit_git_forms = select_forms(args.request, pages, tool)
            if any(
                len(form.path) > 1
                and form.path[1] not in RECIPES
                and re.search(rf"(?<![\w-]){re.escape(path)}(?![\w-])", args.request, re.I)
                for path, form in explicit_git_forms.items()
            ):
                return catalog_preview(
                    args.request,
                    pages,
                    tool,
                    args.port,
                    cache_prompt=not args.no_prompt_cache,
                    run=should_run,
                )
            progress("Searching indexed Git help for supported actions")
            supported = capabilities(pages)
            if not supported:
                raise ValueError("no supported commands in this catalog")
            progress(f"Found {len(supported)} supported Git command form(s); preparing a plan")
            with TerminalProgress().waiting("Planning with the local model"):
                plan = propose(
                    args.request, supported, args.port, cache_prompt=not args.no_prompt_cache
                )
            progress("Checking planned Git command against indexed help")
            commands, notes = render(
                plan,
                supported,
                rules={command: page_rules(pages[f"git {command}"]) for command in supported},
                request=args.request,
                pages=pages,
            )
            if commands:
                print(" && ".join(shlex.join(command) for command in commands))
            for note in notes:
                print(f"  {note}")
            progress("Command validated against indexed help; ready for review", color="32")
            if commands and should_run and confirm_run():
                shell = " && ".join(shlex.join(command) for command in commands)
                return subprocess.run(shell, shell=True, check=False).returncode
            return 0 if commands else 1
    except KeyboardInterrupt:
        progress("commander: cancelled", color="33")
        return 130
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        progress(f"commander: {exc}", color="31")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
