"""Show validated commands and own their confirmed execution.

This module owns prompts, child processes, exit status, and cleanup on interruption."""

import shlex
import subprocess
import sys
from .docker_lifecycle import execute_lifecycle
from .request_routing import QUICK_REQUESTS
from .terminal_progress import progress
from .terminal_review import print_suggestion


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
    """Check the fixed-recipe allowlist and ask before starting argv."""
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
    """Show the Docker state checks, then execute only after confirmation."""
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
