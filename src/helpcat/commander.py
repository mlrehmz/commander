"""Index installed help and print validated command suggestions."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from .catalog_cache import list_catalogs, read_saved_catalog, remove_catalog
from .command_index import SAFE_COMMAND, import_help, index_explicit_help, index_tool
from .docker_lifecycle import (
    execute_lifecycle,
    lifecycle_plan,
    pull_and_run_plan,
    remove_namespace_plan,
)
from .engines import load_engine
from .invocations import (
    action_clauses,
    check_action_coverage,
    compile_invocations,
    exact_phrase_forms,
    inferred_options,
    form_from_page,
    form_help_notes,
    matches_action,
    requested_actions,
    separate_switches,
    select_forms,
    stdin_form,
    terms,
)
from .model_client import request_plan
from .planning_context import QUOTED_VALUE, check_paths, invocation_choices
from .terminal_progress import TerminalProgress
from .terminal_review import inspect_help, print_suggestion
from .usage_rules import documented_conflicts

# Each option is checked against the installed help before it is offered.
RECIPES = {"add": {"-A": False}, "commit": {"-m": True}, "status": {"--short": False}, "log": {}}
QUICK_REQUESTS = {
    ("git", "show a short git status"): ("git status", "--short"),
    ("git", "show git status in short form"): ("git status", "--short"),
    ("docker", "list running containers"): ("docker container ls", None),
    ("docker", "list all containers"): ("docker container ls", "--all"),
    ("docker", "list all docker containers"): ("docker container ls", "--all"),
    ("ls", "list all the files and subfolders in the current working directory"): ("ls", "-a"),
}
GIT_STAGE_COMMIT = re.compile(
    r"""(?:git\s+)?stage\s+(?P<path>"[^"\n]+"|'[^'\n]+'|[^\s"'.,][^\s"',]*)"""
    r"""(?:,?\s+(?:and then|and|then))\s+commit(?:\s+it)?\s+with\s+message\s+"""
    r"""(?P<message>"[^"\n]+"|'[^'\n]+')\.?""",
    re.I,
)
GIT_STAGE_ALL = re.compile(
    r"\b(?:stage|add)\s+(?:everything|all|every\s+(?:change|file))"
    r"(?=$|[\s,;!?]|\.(?:\s|$))",
    re.I,
)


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
    """Format one indexed option and the line that documents it."""
    page = pages.get(path)
    if not page:
        raise ValueError(f"no indexed help page for {path}")
    found = flag_evidence(page["catalog"], flag)
    if found:
        _, excerpt, line = found
        excerpt = re.split(r"\n[ \t]*-{1,2}[\w-]", excerpt, maxsplit=1)[0].rstrip()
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


def browse_help(pages, path):
    """Open the indexed option list, with a plain output fallback."""
    if path not in pages:
        raise ValueError(f"no indexed help page for {path}")
    page = pages[path]
    form = form_from_page(page)
    names = set(form.options) if form else set()
    names.update(alias["value"] for flag in page["catalog"]["flags"] for alias in flag["aliases"])
    entries = []
    for name in sorted(names):
        try:
            entries.append((name, explain_flag(pages, path, name)))
        except ValueError:
            continue
    if not entries:
        print(f"No indexed option explanations for {path}.")
    elif not inspect_help(path, entries):
        for _, explanation in entries:
            print(explanation)
    return 0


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
            atom(flag)
            if flag not in supported[command]:
                raise ValueError(f"{flag} is unavailable for git {command}")
            args.append(flag)
            if RECIPES[command][flag]:
                value = atom(value)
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


def check_unconditional_request(request):
    prose = QUOTED_VALUE.sub(" ", request)
    if re.search(r"\b(if|unless|otherwise)\b", prose, re.I):
        raise ValueError("conditional workflows need a state check; no command was produced")


def catalog_preview(request, pages, tool, port, *, cache_prompt, ordered=(), links=(), run=False):
    check_unconditional_request(request)
    progress("Searching indexed help for matching command forms")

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
        operands, options = separate_switches(step["args"], step["options"], choices.forms[path])
        bindings = choices.bindings.get(path, {})
        if any(name not in options or options[name] != value for name, value in bindings.items()):
            raise ValueError("model did not preserve the explicitly supplied options")
        check_paths(
            choices.request,
            [arg for arg in operands if arg not in choices.generated_args.get(path, set())],
        )
        if len(operands) < choices.specs[path]["properties"]["args"][
            "minItems"
        ] or not choices.required_args.get(path, set()).issubset(operands):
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
    return review_invocations(commands, notes, links=links, run=run)


def review_invocations(commands, notes, *, links=(), run=False):
    """Display the validated argv and run it only after inline confirmation."""
    progress("Command validated against indexed help; ready for review", color="32")
    links = links or ("&&",) * (len(commands) - 1)
    shell = shlex.join(commands[0])
    for link, command in zip(links, commands[1:], strict=True):
        shell += f" {link} {shlex.join(command)}"
    print_suggestion(shell, notes)
    if run and confirm_run():
        start = 0
        for end, link in enumerate((*links, "&&"), 1):
            if link == "&&":
                group = commands[start:end]
                code = (
                    subprocess.run(group[0], check=False).returncode
                    if len(group) == 1
                    else run_pipeline(group)
                )
                if code:
                    return 128 - code if code < 0 else code
                start = end
    return 0


def run_pipeline(commands):
    """Connect the reviewed commands and wait for every stage."""
    children = []
    upstream = None
    try:
        for index, argv in enumerate(commands):
            try:
                child = subprocess.Popen(
                    argv,
                    stdin=upstream,
                    stdout=subprocess.PIPE if index < len(commands) - 1 else None,
                )
            finally:
                if upstream is not None:
                    upstream.close()
            children.append(child)
            upstream = child.stdout
        codes = [child.wait() for child in reversed(children)]
    except BaseException:
        for child in children:
            child.kill()
        for child in children:
            child.wait()
        raise
    return next((code for code in codes if code), 0)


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
    """Ask in the current terminal before running a suggestion."""
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("running a suggestion requires both review and confirmation in a terminal")
    try:
        approved = input("Run this command? [y/N] ").strip().casefold() in ("y", "yes")
    except EOFError:
        approved = False
    if not approved:
        progress("Cancelled", color="33")
    return approved


def show_lifecycle(plan, *, run, prog, request):
    pull_label = "If absent" if plan.cleanup else "Pull"
    overview = [
        f"Docker workflow for {plan.image}",
        f"  1. Check local image: {shlex.join(plan.inspect)}",
        f"  2. {pull_label}: {shlex.join(plan.pull)}",
        f"  3. Run the resolved image in a temporary container: {shlex.join(plan.run)}",
    ]
    if plan.remove:
        overview.append(
            f"  4. Only if this run pulled it and the tag is unchanged: {shlex.join(plan.remove)}"
        )
    overview.append("  The container is removed when it exits.")
    if plan.cleanup:
        overview.append("  An existing image is reused and kept.")
    command = "\n".join(overview)
    print_suggestion(command, plan.notes)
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


def infer_tool(request, known, directory, selected_catalog=None):
    phrase = " ".join(request.lower().split()).removesuffix(".")
    words = set(phrase.split())
    named = named_tools(request, known)
    if len(named) > 1:
        raise ValueError("the request names multiple indexed tools; choose one with :: --tool")
    if named:
        return named.pop()
    for tool, example in QUICK_REQUESTS:
        if phrase == example:
            return tool
    if GIT_STAGE_COMMIT.fullmatch(request.strip()):
        return "git"
    if "docker.io/" in phrase or ("git" not in words and phrase.startswith("pull ")):
        return "docker"
    selected_tools = set()
    if selected_catalog is not None and selected_catalog.is_file():
        selected_pages = read_saved_catalog(selected_catalog).get("pages", {})
        selected_tools = {
            command_path[0]
            for page in selected_pages.values()
            if isinstance(page, dict)
            and isinstance((command_path := page.get("catalog", {}).get("command_path")), list)
            and command_path
        }
        if len(selected_tools) == 1:
            return selected_tools.pop()
    ranks = []
    for tool in known:
        target = (
            selected_catalog
            if selected_catalog is not None
            and (selected_catalog.stem == tool or tool in selected_tools)
            else directory / f"{tool}.json"
        )
        if not target.is_file():
            continue
        pages = read_saved_catalog(target)["pages"]
        forms = select_forms(request, pages, tool)
        for path, form in forms.items():
            overlap = len(terms(request) & terms(form.description))
            path_overlap = len(terms(request) & terms(" ".join(form.path[1:])))
            score = 2 * overlap + 6 * path_overlap
            if inferred_options(request, form):
                score += 5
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
    return "git"


def main(argv=None):
    prog = "cmd" if Path(sys.argv[0]).name == "cmd" else "commander"
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Build help-validated terminal commands from plain language and explain options.",
        epilog=(
            "Examples:\n"
            f"  {prog} list\n"
            f"  {prog} index docker\n"
            f'  {prog} "List all containers"\n'
            f'  {prog} :: --preview "Docker pull hello-world image then run it"\n'
            f"  {prog} inspect docker container ls\n"
            f"  {prog} remove docker\n\n"
            "Requests reuse saved help under ${XDG_CACHE_HOME:-$HOME/.cache}/commander/.\n"
            "Review a suggestion and type y to run it."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    default = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    parser.add_argument(
        "--catalog", type=Path, help="use this saved catalog instead of the default cache"
    )
    commands = parser.add_subparsers(dest="operation", required=True)
    builtins = ("git", "docker")
    commands.add_parser("list", help="list saved help catalogs and their disk usage")
    remove = commands.add_parser("remove", aliases=["delete"], help="delete one saved help catalog")
    remove.add_argument("tool", nargs="?", help="tool name (omit with --catalog PATH)")
    remove.add_argument("-y", "--yes", action="store_true", help="skip removal confirmation")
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
    inspect = commands.add_parser("inspect", help="browse indexed option explanations")
    inspect.add_argument("path", nargs="+", metavar="COMMAND")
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
        if args.operation == "list":
            return list_catalogs(directory, args.catalog, prog=prog)
        if args.operation in ("remove", "delete"):
            if args.catalog is None and not args.tool:
                raise ValueError("name the tool to remove, or select a catalog with --catalog PATH")
            if args.catalog is None and not re.fullmatch(SAFE_COMMAND, args.tool):
                raise ValueError("invalid tool name")
            target = args.catalog or directory / f"{args.tool}.json"
            return remove_catalog(target, yes=args.yes)
        known = {"git", "docker", *(path.stem for path in directory.glob("*.json"))}
        if args.catalog:
            known.add(args.catalog.stem)
        if args.operation in ("::", "run"):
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
                        pages.update(read_saved_catalog(target)["pages"])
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
        if args.operation in ("explain", "inspect", "rules"):
            tool = args.path[0]
        elif args.operation == "run":
            tool = args.tool or infer_tool(args.request, known, directory, args.catalog)
        elif args.operation == "::" and args.tool is None:
            tool = infer_tool(args.request, known, directory, args.catalog)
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
            pages = read_saved_catalog(target)["pages"]
            if args.operation == "explain":
                print(explain_flag(pages, " ".join(args.path), args.flag))
                return 0
            if args.operation == "inspect":
                return browse_help(pages, " ".join(args.path))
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
                print_suggestion(command, explanations)
                return run_quick_suggestion(tool, command) if should_run else 0
            if tool == "docker" and (plan := lifecycle_plan(args.request, pages)):
                return show_lifecycle(plan, run=should_run, prog=prog, request=args.request)
            if tool == "docker" and (plan := pull_and_run_plan(args.request, pages)):
                return review_invocations(*plan, run=should_run)
            if tool == "docker" and (plan := remove_namespace_plan(args.request, pages)):
                commands, notes = plan
                if not commands:
                    print(notes[0])
                    return 0
                return review_invocations(commands, notes, run=should_run)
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
            check_unconditional_request(args.request)
            progress("Searching indexed Git help for supported actions")
            supported = capabilities(pages)
            if not supported:
                raise ValueError("no supported commands in this catalog")
            if match := GIT_STAGE_COMMIT.fullmatch(args.request.strip()):
                path, message = match.group("path", "message")
                if path.startswith(("'", '"')):
                    path = path[1:-1]
                plan = {
                    "steps": [
                        {"command": "add", "options": {}, "paths": [path]},
                        {"command": "commit", "options": {"-m": message[1:-1]}, "paths": []},
                    ]
                }
                commands, notes = render(plan, supported, request=args.request, pages=pages)
                return review_invocations(commands, notes, run=should_run)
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
                return review_invocations(commands, notes, run=should_run)
            for note in notes:
                print(f"  {note}")
            return 1
    except KeyboardInterrupt:
        progress("commander: cancelled", color="33")
        return 130
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        progress(f"commander: {exc}", color="31")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
