"""Compile and run a confirmed Docker Hub image lifecycle."""

from dataclasses import dataclass
import json
import re
import subprocess

from .invocations import compile_invocations
from .command_forms import form_from_page


IMAGE_NAME = r"(?:docker\.io/)?(?:library/)?[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[\w][\w.-]*)?"
PULL = re.compile(
    rf"(?:docker )?pull (?:the )?(?:official )?(?P<image>{IMAGE_NAME})"
    r"(?: image)?(?: from docker hub)?",
    re.I,
)
RUN = re.compile(
    r"run it(?: once)?(?: in a temporary container)?"
    r"(?: so i can (?:see|check for) (?:the )?(?:hello message|output|result))?",
    re.I,
)
REMOVE_CONTAINER = re.compile(
    r"(?:remove|delete) the (?:temporary )?container after it (?:exits|finishes)", re.I
)
REMOVE_IF_NEW = re.compile(
    r"(?:remove|delete) (?:only )?(?:the|that) image (?:only )?if "
    r"(?:this run pulled it for the first time|it was newly pulled|"
    r"it was pulled by this run|it wasn't already present)",
    re.I,
)
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
IMAGE_NAMESPACE = re.compile(
    r"(?:docker )?(?:delete|remove) (?:all )?(?:the )?images "
    r"(?:in|under|with (?:the )?prefix) (?P<prefix>[a-z0-9][a-z0-9._-]*/(?:[a-z0-9][a-z0-9._-]*/)*)\s*[.!]?",
    re.I,
)
LOCAL_REPOSITORY = re.compile(r"[a-z0-9][a-z0-9._-]*(?::[0-9]+)?(?:/[a-z0-9][a-z0-9._-]*)+")
LOCAL_TAG = re.compile(r"[\w][\w.-]{0,127}", re.ASCII)


@dataclass(frozen=True)
class ImageLifecycle:
    """A reviewed Docker workflow with explicit image and cleanup commands."""

    image: str
    cleanup: bool
    inspect: list[str]
    pull: list[str]
    run: list[str]
    remove: list[str] | None
    notes: list[str]


def pull_and_run_plan(request, pages):
    """Bind a named image to both steps of a plain pull-and-run request."""
    text = " ".join(request.strip().rstrip(".!?").split())
    parts = re.split(r"\s+(?:and then|then|and)\s+(?=run it\b)", text, maxsplit=1, flags=re.I)
    if len(parts) != 2 or not re.fullmatch(r"run it(?: once)?", parts[1], re.I):
        return None
    pull = PULL.fullmatch(parts[0].rstrip(","))
    if pull is None:
        return None
    forms = {
        path: form_from_page(pages[path]) for path in ("docker pull", "docker run") if path in pages
    }
    if len(forms) != 2 or not all(forms.values()):
        raise ValueError("indexed help needs docker pull and docker run; run cmd index docker")
    steps = [{"path": path, "options": {}, "args": [pull["image"]]} for path in forms]
    return compile_invocations({"steps": steps}, pages, forms)


def remove_namespace_plan(request, pages):
    """Resolve a local namespace to exact tags before asking for confirmation."""
    match = IMAGE_NAMESPACE.fullmatch(request.strip())
    if match is None:
        return None
    prefix = match["prefix"].lower()
    forms = {
        path: form_from_page(pages[path])
        for path in ("docker image ls", "docker image rm")
        if path in pages
    }
    if len(forms) != 2 or not all(forms.values()):
        raise ValueError(
            "indexed help needs docker image ls and docker image rm; run cmd index docker"
        )
    listing = {"path": "docker image ls", "options": {"--format": "json"}, "args": []}
    commands, _ = compile_invocations({"steps": [listing]}, pages, forms)
    result = subprocess.run(commands[0], text=True, capture_output=True, check=False, timeout=10)
    if result.returncode:
        raise ValueError(f"could not list local Docker images: {result.stderr.strip()}")
    refs = set()
    for line in result.stdout.splitlines():
        row = json.loads(line)
        repository, tag = row["Repository"], row["Tag"]
        if repository.startswith(prefix) and tag != "<none>":
            if not LOCAL_REPOSITORY.fullmatch(repository) or not LOCAL_TAG.fullmatch(tag):
                raise ValueError("Docker returned an invalid image reference")
            refs.add(f"{repository}:{tag}")
    if not refs:
        return [], [f"No local image tags match {prefix}"]
    if len(refs) > 100:
        raise ValueError(f"{len(refs)} image tags match {prefix}; choose a narrower namespace")
    removal = {"path": "docker image rm", "options": {}, "args": sorted(refs)}
    return compile_invocations({"steps": [removal]}, pages, forms)


def lifecycle_plan(request, pages):
    # Recognize explicit, complete requests. Other prose can use the catalog planner.
    """Recognize the supported image workflow and build its review plan.

    Return None for other requests. Live image checks happen after approval."""
    text = " ".join(request.strip().rstrip(".!?").split())
    clauses = re.split(
        r"[.!?] +|, +(?:then +)?(?=(?:run|remove|delete)\b)"
        r"|\b(?:and|then) +(?=(?:run|remove|delete)\b)",
        text,
        flags=re.I,
    )
    clauses = [clause.strip() for clause in clauses]
    if not 2 <= len(clauses) <= 4:
        return None
    pull = PULL.fullmatch(clauses[0])
    if pull is None or RUN.fullmatch(clauses[1]) is None:
        return None
    temporary = "temporary container" in clauses[1].lower()
    remainder = clauses[2:]
    if remainder and REMOVE_CONTAINER.fullmatch(remainder[0]):
        temporary = True
        remainder = remainder[1:]
    if not temporary or (
        remainder and (len(remainder) != 1 or not REMOVE_IF_NEW.fullmatch(remainder[0]))
    ):
        return None

    image = pull["image"].removeprefix("docker.io/").removeprefix("library/")
    if not re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?", image):
        raise ValueError("expected an official Docker Hub image name")
    if ":" not in image:
        image += ":latest"
    reference = "docker.io/library/" + image
    cleanup = bool(remainder)
    steps = [
        {
            "path": "docker image ls",
            "options": {"--quiet": None, "--no-trunc": None},
            "args": [image],
        },
        {"path": "docker pull", "options": {}, "args": [reference]},
        {"path": "docker run", "options": {"--rm": None, "--pull": "never"}, "args": [reference]},
    ]
    if cleanup:
        steps.append(
            {"path": "docker image rm", "options": {"--no-prune": None}, "args": [reference]}
        )
    forms = {}
    for step in steps:
        path = step["path"]
        form = form_from_page(pages[path]) if path in pages else None
        if form is None:
            raise ValueError(f"indexed help does not describe {path}; run cmd index docker")
        forms[path] = form
    argv, notes = compile_invocations({"steps": steps}, pages, forms)
    return ImageLifecycle(reference, cleanup, *argv[:3], argv[3] if cleanup else None, notes)


def image_id(argv):
    """Read the local image ID; return None when the tag is absent."""
    result = subprocess.run(argv, text=True, capture_output=True, check=False, timeout=10)
    if result.returncode:
        raise ValueError(f"could not check the local image: {result.stderr.strip()}")
    ids = set(result.stdout.split())
    if ids and (len(ids) != 1 or not IMAGE_ID.fullmatch(next(iter(ids)))):
        raise ValueError("Docker returned an ambiguous image ID")
    return next(iter(ids), None)


def execute_lifecycle(plan, status):
    """Run the approved workflow and keep cleanup tied to this run.

    Use the resolved image ID. Remove a tag only when this run pulled it
    and the tag still points to that image."""
    old = image_id(plan.inspect)
    if old is None or not plan.cleanup:
        status(f"Pulling {plan.image}")
        result = subprocess.run(plan.pull, check=False)
        if result.returncode:
            return result.returncode
        resolved = image_id(plan.inspect)
        if resolved is None:
            raise ValueError("the pulled image could not be identified locally")
    else:
        status(f"Using the existing local image {plan.image}")
        resolved = old
    status("Running a temporary container")
    exit_code = 0
    try:
        exit_code = subprocess.run([*plan.run[:-1], resolved], check=False).returncode
    finally:
        if plan.remove:
            try:
                if old is not None:
                    status("Keeping the image because it was already present")
                elif image_id(plan.inspect) == resolved:
                    status(f"Removing the image pulled by this run: {plan.image}")
                    result = subprocess.run(plan.remove, check=False)
                    exit_code = exit_code or result.returncode
                else:
                    status("Keeping the tag because its local image changed")
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                status(f"Image cleanup skipped: {exc}")
                exit_code = exit_code or 2
    return exit_code
