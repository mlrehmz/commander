"""Choose a tool, a fixed recipe, or ordered request steps.

Saved catalogs supply candidates. Ambiguous tool matches raise ValueError."""

import re
from .catalog_cache import read_saved_catalog
from .command_index import SAFE_COMMAND
from .command_forms import form_from_page, form_help_notes, terms
from .command_matching import inferred_options, select_forms
from .help_display import explain_flag
from .planning_context import QUOTED_VALUE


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


WORKFLOW_LINK = re.compile(
    r"(?<![\w./-])(?:(?:and\s+)?(?:then\s+)?"
    r"pipe\s+(?:its|the)\s+(?:(?:decoded|resulting)\s+)?(?:output|result)\s+"
    r"(?:into|to|through)|(?P<then>(?:and\s+)?then))(?=\s)",
    re.I,
)


def quick_suggestion(tool, prompt, pages):
    """Return a fixed recipe only when its command and flag have saved help."""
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


def check_unconditional_request(request):
    """Reject unsupported if/unless branches before asking the model."""
    prose = QUOTED_VALUE.sub(" ", request)
    if re.search(r"\b(if|unless|otherwise)\b", prose, re.I):
        raise ValueError("conditional workflows need a state check; no command was produced")


def workflow_parts(request):
    """Split named instructions into ordered steps and pipe links.

    Quoted values stay intact. Only recognized linking phrases create steps."""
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
    """Find explicit tool names outside quoted user values."""
    prose = QUOTED_VALUE.sub(" ", request).lower().strip().removesuffix(".")
    return {
        tool
        for tool in known
        if re.fullmatch(SAFE_COMMAND, tool)
        and re.search(rf"(?<![\w/.-]){re.escape(tool.lower())}(?![\w/.-])", prose)
    }


def infer_tool(request, known, directory, selected_catalog=None):
    """Choose an explicit, selected, or clearly matching indexed tool.

    Read only saved snapshots. Ambiguous matches raise ValueError; the
    existing Git fallback applies when matching finds no clear candidate."""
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
