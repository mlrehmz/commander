"""Parse Commander CLI input and route it to the owning module.

Catalog writes, planning, and confirmed execution have separate owners."""

import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from .catalog_cache import list_catalogs, read_saved_catalog, remove_catalog
from .catalog_planning import catalog_preview
from .command_execution import review_invocations, run_quick_suggestion, show_lifecycle
from .command_index import SAFE_COMMAND, import_help, index_explicit_help, index_tool
from .command_matching import select_forms
from .docker_lifecycle import lifecycle_plan, pull_and_run_plan, remove_namespace_plan
from .engines import load_engine
from .git_planning import RECIPES, capabilities, propose, render
from .help_display import browse_help, describe_rule, explain_flag, page_rules
from .request_routing import (
    GIT_STAGE_COMMIT,
    check_unconditional_request,
    infer_tool,
    named_tools,
    quick_suggestion,
    workflow_parts,
)
from .terminal_progress import TerminalProgress, progress
from .terminal_review import print_suggestion


def _parse_args(argv, prog):
    """Read CLI options and expand the one-request shortcut."""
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
    parser.add_argument(
        "--catalog", type=Path, help="use this saved catalog instead of the default cache"
    )
    commands = parser.add_subparsers(dest="operation", required=True)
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
    return parser.parse_args(argv)


def _ordered_request(args, known, directory, *, run):
    """Plan named steps together; return None for the single-tool route."""
    if args.tool:
        known.add(args.tool)
    clauses, links = workflow_parts(args.request)
    named = [named_tools(clause, known) for clause in clauses]
    if "|" in links and not all(len(names) == 1 for names in named):
        raise ValueError("name one indexed tool in each step of the pipeline")
    if clauses and all(len(names) == 1 for names in named):
        ordered = [(clause, names.pop()) for clause, names in zip(clauses, named, strict=True)]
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
                run=run,
            )


def _index(args, tool, target):
    """Import supplied help or capture installed help into one catalog."""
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
    if tool in ("git", "docker") and not args.path:
        index_tool(tool, executable, engine, target, jobs=args.jobs)
    else:
        index_explicit_help(path, executable, engine, target)
    return 0


def _suggest(args, tool, pages, *, run, prog):
    """Choose a recipe or model plan, then hand valid argv to review."""
    quick = quick_suggestion(tool, args.request, pages)
    if quick is not None:
        command, explanations = quick
        print_suggestion(command, explanations)
        return run_quick_suggestion(tool, command) if run else 0
    if tool == "docker" and (plan := lifecycle_plan(args.request, pages)):
        return show_lifecycle(plan, run=run, prog=prog, request=args.request)
    if tool == "docker" and (plan := pull_and_run_plan(args.request, pages)):
        return review_invocations(*plan, run=run)
    if tool == "docker" and (plan := remove_namespace_plan(args.request, pages)):
        commands, notes = plan
        if not commands:
            print(notes[0])
            return 0
        return review_invocations(commands, notes, run=run)
    if tool != "git":
        return catalog_preview(
            args.request,
            pages,
            tool,
            args.port,
            cache_prompt=not args.no_prompt_cache,
            run=run,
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
            run=run,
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
        return review_invocations(commands, notes, run=run)
    progress(f"Found {len(supported)} supported Git command form(s); preparing a plan")
    with TerminalProgress().waiting("Planning with the local model"):
        plan = propose(args.request, supported, args.port, cache_prompt=not args.no_prompt_cache)
    progress("Checking planned Git command against indexed help")
    commands, notes = render(
        plan,
        supported,
        rules={command: page_rules(pages[f"git {command}"]) for command in supported},
        request=args.request,
        pages=pages,
    )
    if commands:
        return review_invocations(commands, notes, run=run)
    for note in notes:
        print(f"  {note}")
    return 1


def main(argv=None):
    """Route one CLI call and translate known failures into exit codes.

    Preview returns without execution. Running a suggestion goes through
    the shared terminal review and confirmation boundary."""
    prog = "cmd" if Path(sys.argv[0]).name == "cmd" else "commander"
    args = _parse_args(argv, prog)
    default = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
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
            result = _ordered_request(args, known, directory, run=should_run)
            if result is not None:
                return result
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
            return _index(args, tool, target)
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
            return _suggest(args, tool, pages, run=should_run, prog=prog)
    except KeyboardInterrupt:
        progress("commander: cancelled", color="33")
        return 130
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        progress(f"commander: {exc}", color="31")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
