"""Collect help pages and report progress as command paths are discovered."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from time import monotonic

from . import parse_help
from .catalog_cache import read_saved_catalog
from .core import MAX_INPUT_BYTES
from .terminal_progress import TerminalProgress
from .usage_rules import documented_conflicts

NAME = r"[a-z0-9][a-z0-9-]*"
SAFE_COMMAND = r"[a-zA-Z0-9][a-zA-Z0-9_.+-]*"
MAX_DEPTH = 5
MAX_PAGES = 384


def help_environment(cwd):
    """Return a reduced environment for installed-tool help calls."""
    return {
        "PATH": os.defpath,
        "HOME": cwd,
        "XDG_CONFIG_HOME": cwd,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_PAGER": "cat",
        "DOCKER_CONFIG": cwd,
        "DOCKER_HOST": f"unix://{cwd}/docker.sock",
        "DOCKER_CLI_HINTS": "false",
        "LC_ALL": "C",
    }


def initialize_git_context(executable, cwd):
    """Create a temporary Git context with local configuration isolated."""
    result = subprocess.run(
        ["git", "init", "--quiet"],
        executable=executable,
        cwd=cwd,
        env=help_environment(cwd),
        capture_output=True,
        timeout=4,
        check=False,
    )
    if result.returncode:
        raise ValueError("could not prepare an isolated repository for Git help")


def capture_help(tool, executable, args, cwd):
    """Capture help from a trusted installed tool in a temporary directory.

    Apply the help timeout and output limit. This is not a sandbox for an
    untrusted executable."""
    result = subprocess.run(
        [tool, *args],
        executable=executable,
        cwd=cwd,
        env=help_environment(cwd),
        capture_output=True,
        timeout=4,
        check=False,
    )
    data = result.stdout + result.stderr
    accepted = (0, 129) if tool == "git" else (0,)
    if result.returncode not in accepted or len(data) > MAX_INPUT_BYTES:
        raise ValueError(f"help unavailable (exit {result.returncode})")
    return data.decode("utf-8", errors="replace")


def git_advertised_paths(source, path):
    """Find built-in Git command paths printed in usage text."""
    pending = [path]
    children = {}
    while pending:
        parent = pending.pop()
        if len(parent) > MAX_DEPTH:
            continue
        prefix = r"(?:usage:|or:)[ \t]+" + re.escape(" ".join(parent))
        names = re.findall(
            rf"^[ \t]*{prefix}(?=[ \t]|$)(?:[ \t]+\[[^\n]*?\])*?[ \t]+({NAME})(?=[ \t]|$)",
            source,
            re.M,
        )
        for name in names:
            child = (*parent, name)
            key = " ".join(child)
            if key not in children:
                children[key] = " ".join(parent)
                pending.append(child)
    return children


def docker_children(source, path):
    """Read advertised Docker children and omit marked plugin entries."""
    section = False
    children = {}
    for line in source.splitlines():
        if re.fullmatch(r"(?:[A-Za-z]+ )*Commands:", line):
            section = True
        elif section:
            row = re.fullmatch(rf"  ({NAME})(\*)?\s{{2,}}\S.*", line)
            if row:
                name, plugin = row.groups()
                if not plugin:
                    children[" ".join((*path, name))] = " ".join(path)
            elif not line.strip() or not line.startswith(" "):
                section = False
    return children


def help_arguments(path):
    """Return the help arguments for a supported installed-tool adapter."""
    tool, *tail = path
    if tool == "git":
        return [*tail, "-h"]
    if tool == "docker":
        return ["help", *tail]
    return [*tail, "--help"]


def index_page(tool, executable, path, cwd, engine):
    """Capture one help page and parse it into a catalog result."""
    source = capture_help(tool, executable, help_arguments(path), cwd)
    catalog = parse_help(source, command_path=path, engine=engine)
    if catalog["status"] == "failed":
        raise ValueError("HelpCat could not extract a catalog")
    children = (
        git_advertised_paths(source, path) if tool == "git" else docker_children(source, path)
    )
    return {"catalog": catalog, "children": children, "usage_rules": documented_conflicts(catalog)}


def import_help(path, help_file, engine, target):
    """Add a user-supplied help page without invoking the documented program."""
    with help_file.open("rb") as stream:
        raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        raise ValueError("help file exceeds the input size limit")
    save_help_page(path, raw.decode("utf-8"), engine, target)


def index_explicit_help(path, executable, engine, target):
    """Fetch a specific installed command's help without guessing child paths."""
    with TemporaryDirectory(prefix=f"commander-{path[0]}-") as cwd:
        if path[0] == "git":
            initialize_git_context(executable, cwd)
        source = capture_help(path[0], executable, help_arguments(path), cwd)
    save_help_page(path, source, engine, target)


def save_help_page(path, source, engine, target):
    """Add a supplied page after checking its exact command path.

    Load and validate any old snapshot before replacing it. A mismatched
    usage path raises ValueError and leaves the saved catalog alone."""
    key = " ".join(path)
    usage = (
        rf"^[ \t]*(?i:usage):[ \t]+{re.escape(key)}"
        r"(?:[ \t]*$|[ \t]+(?=[-\[<{(]|[A-Z][A-Z0-9_-]*(?:[ \t\[.:|]|$)))"
    )
    if not re.search(usage, source, flags=re.M):
        raise ValueError(f"the help text does not document the specified path: {key}")
    catalog = parse_help(source, command_path=path, engine=engine)
    if catalog["status"] == "failed":
        raise ValueError("HelpCat could not extract a catalog")
    snapshot = (
        read_saved_catalog(target)
        if target.exists() or target.is_symlink()
        else {"version": f"{path[0]} (imported help)", "pages": {}, "failures": {}}
    )
    if any(not (name == path[0] or name.startswith(path[0] + " ")) for name in snapshot["pages"]):
        raise ValueError("the destination catalog belongs to another tool")
    snapshot["pages"][key] = {
        "catalog": catalog,
        "children": {},
        "usage_rules": documented_conflicts(catalog),
    }
    snapshot.setdefault("failures", {}).pop(key, None)
    save_snapshot(snapshot, target)
    print(f"Indexed {key} from help ({catalog['status']})")
    print(f"Saved {target}")


def save_snapshot(snapshot, target):
    """Write one complete help snapshot with an atomic file replacement."""
    snapshot["indexed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            json.dump(snapshot, out)
            out.close()
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)


def index_batch(pool, tool, executable, batch, cwd, engine, pages, failures, display, jobs):
    """Capture a batch with a bounded worker pool and collect its results."""
    tasks = {
        pool.submit(index_page, tool, executable, path, cwd, engine): " ".join(path)
        for path in batch
    }
    stage = f"Depth {len(batch[0]) - 1}"
    display.batch(stage, 0, len(tasks), "Reading help", min(jobs, len(tasks)))
    for done, task in enumerate(as_completed(tasks), 1):
        key = tasks[task]
        try:
            page = task.result()
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            failures[key] = str(exc)
            latest = f"Skipped {key} ({exc})"
        else:
            pages[key] = page
            latest = f"{key} ({page['catalog']['status']})"
        display.batch(stage, done, len(tasks), latest, min(jobs, len(tasks)))


def index_tool(tool, executable, engine, target, *, jobs):
    """Discover supported built-in pages and save one tool snapshot.

    This function owns the worker pools and temporary capture directory.
    Skipped pages are reported rather than treated as parsed help."""
    pages, failures = {}, {}
    display = TerminalProgress()
    start = monotonic()
    display.message(f"Indexing {tool} help")
    with TemporaryDirectory(prefix=f"commander-{tool}-") as cwd:
        if tool == "git":
            initialize_git_context(executable, cwd)
        version = capture_help(tool, executable, ["--version"], cwd).strip()
        root = (tool,)
        batch = [root]
        git_commands = []
        if tool == "git":
            builtins = capture_help(tool, executable, ["--list-cmds=builtins"], cwd).split()
            git_commands = sorted({(tool, name) for name in builtins if re.fullmatch(NAME, name)})
            if not git_commands:
                raise ValueError("installed Git did not list any built-in commands")
        seen = {root}
        limit_reached = False
        pool = ThreadPoolExecutor(max_workers=jobs)
        try:
            while batch:
                index_batch(
                    pool, tool, executable, batch, cwd, engine, pages, failures, display, jobs
                )
                if tool == "git" and git_commands:
                    candidates, git_commands = git_commands, []
                else:
                    candidates = sorted(
                        {
                            tuple(child.split())
                            for path in batch
                            for child in pages.get(" ".join(path), {}).get("children", {})
                        }
                        - seen
                    )
                batch = [path for path in candidates if len(path) <= MAX_DEPTH + 1]
                batch = batch[: MAX_PAGES - len(seen)]
                limit_reached |= len(batch) != len(candidates)
                seen.update(batch)
        finally:
            display.clear()
            pool.shutdown(wait=True, cancel_futures=True)
    if not pages or (tool == "git" and set(pages) == {tool}):
        detail = failures.get(tool, "no help pages found")
        raise ValueError(f"could not index {tool}: {detail}")
    snapshot = {
        "version": version,
        "pages": dict(sorted(pages.items())),
        "failures": dict(sorted(failures.items())),
    }
    save_snapshot(snapshot, target)
    failed = f" · {len(failures)} skipped" if failures else ""
    partial = sum(page["catalog"]["status"] == "partial" for page in pages.values())
    flags = [flag for page in pages.values() for flag in page["catalog"]["flags"]]
    spellings = sum(len(flag["aliases"]) for flag in flags)
    refs = sum(len(page["usage_rules"]) for page in pages.values())
    print(
        f"{version} indexed in {monotonic() - start:.1f}s · {len(pages)} help pages"
        f" ({partial} partial) · {len(flags)} option records · {spellings} spellings"
        f" · {refs} documented conflicts{failed}"
    )
    if tool == "git":
        advertised = {child for page in pages.values() for child in page["children"]} - pages.keys()
        print(f"{len(advertised)} nested paths advertised in Git usage")
    if limit_reached:
        print("Discovery reached the depth or page limit.")
    print(f"Saved {target}")
    if failures:
        print("Skipped help pages:")
        for path, reason in sorted(failures.items()):
            print(f"  {path}: {reason}")
