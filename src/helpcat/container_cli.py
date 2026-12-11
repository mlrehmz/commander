"""The container exposes previews and stdin parsing."""

import argparse
import json
import shlex
import sys

from . import ParserEngine, parse_help
from .request_routing import QUICK_REQUESTS
from .core import MAX_INPUT_BYTES
from .invocations import compile_invocations
from .command_forms import form_from_page

DEMO_HELP = {
    "git status": (
        "Usage: git status [<options>] [--] [<pathspec>...]\n\n"
        "Options:\n  -s, --short  Show a compact status of tracked and untracked files.\n"
    ),
    "docker container ls": (
        "Usage: docker container ls [OPTIONS]\n\n"
        "Options:\n  -a, --all  Include stopped containers in the listing.\n"
    ),
}


def parse_stdin(command_path):
    """Read bounded UTF-8 help from stdin and print a JSON catalog."""
    try:
        data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise ValueError("input exceeds 1 MiB")
        if any(not name.isprintable() or not name.strip() for name in command_path):
            raise ValueError("command names must be printable and nonempty")
        catalog = parse_help(
            data.decode("utf-8"), command_path=tuple(command_path), engine=ParserEngine()
        )
    except UnicodeDecodeError:
        print("commander: stdin must be UTF-8", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"commander: {error}", file=sys.stderr)
        return 2
    print(json.dumps(catalog, ensure_ascii=True))
    return int(catalog["status"] == "failed")


def main(argv=None):
    """Preview a bundled recipe or parse stdin inside the restricted image."""
    parser = argparse.ArgumentParser(
        prog="commander", description="Preview sample commands or parse help text from stdin."
    )
    commands = parser.add_subparsers(dest="operation", required=True)
    preview = commands.add_parser("preview", help="show a command and its bundled help")
    preview.add_argument("request", nargs="?", default="Show a short Git status")
    parse = commands.add_parser("parse", help="read help text from stdin and emit JSON")
    parse.add_argument("--command", required=True, action="append", metavar="NAME")
    args = parser.parse_args(argv)
    if args.operation == "parse":
        return parse_stdin(args.command)

    request = " ".join(args.request.lower().split()).removesuffix(".")
    recipe = QUICK_REQUESTS.get(("git", request)) or QUICK_REQUESTS.get(("docker", request))
    if recipe is None:
        parser.error(
            'try "Show a short Git status", "List running containers", or "List all containers"'
        )

    path, flag = recipe
    page = {
        "catalog": parse_help(
            DEMO_HELP[path], command_path=tuple(path.split()), engine=ParserEngine()
        )
    }
    form = form_from_page(page)
    plan = {"steps": [{"path": path, "options": {flag: None} if flag else {}, "args": []}]}
    suggestions, notes = compile_invocations(plan, {path: page}, {path: form})
    print(shlex.join(suggestions[0]))
    print("Bundled help:")
    for note in notes:
        print(f"  {note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
