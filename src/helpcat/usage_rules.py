"""Extract simple option conflicts from a single documented usage form."""

import re


FLAG = r"-[A-Za-z0-9]|--[A-Za-z0-9][A-Za-z0-9-]*"
BRANCH = rf"\s*({FLAG})(?:\s+<[^\s<>\[\]|]+>)?\s*"
CHOICE = re.compile(rf"\[({BRANCH})(\|{BRANCH})+\]")
BRANCH_FLAG = re.compile(BRANCH)
USAGE = re.compile(r"\s*(?:usage|or):\s+", re.IGNORECASE)
FLAG_TOKEN = re.compile(rf"(?<![\w-])(?:{FLAG})(?![\w-])")


def optional_choices(usage):
    """Read explicit option alternatives from a supported usage fragment."""
    lines = [text for _, _, text in usage]
    candidates = []
    depth = 0
    parentheses = 0
    for row, line in enumerate(lines):
        for index, char in enumerate(line):
            if char == "[":
                if depth == 0:
                    start = (row, index)
                depth += 1
            elif char == "]":
                depth -= 1
                if depth < 0:
                    return []
                if depth == 0 and parentheses == 0 and start[0] == row:
                    literal = line[start[1] : index + 1]
                    rest = line[index + 1 :].lstrip()
                    if not rest and row + 1 < len(lines):
                        rest = lines[row + 1].lstrip()
                    if CHOICE.fullmatch(literal) and not rest.startswith(("...", "…")):
                        candidates.append((row, start[1], literal))
            elif depth == 0:
                if char == "(":
                    parentheses += 1
                elif char == ")":
                    parentheses -= 1
                    if parentheses < 0:
                        return []
                elif char == "|" and parentheses == 0:
                    return []
    return candidates if depth == 0 and parentheses == 0 else []


def documented_conflicts(catalog):
    """Return evidence for explicit, top-level optional choices."""
    path = " ".join(catalog["command_path"])
    lines = catalog["source"]["canonical_text"].splitlines()
    headers = [(i, match) for i, line in enumerate(lines) if (match := USAGE.match(line))]
    if len(headers) != 1:
        return []
    first, header = headers[0]
    if not re.match(re.escape(path) + r"(?=\s|$)", lines[first][header.end() :]):
        return []
    start_column = header.end() + len(path)
    usage = [(first + 1, start_column, lines[first][start_column:])]
    for number, line in enumerate(lines[first + 1 :], first + 2):
        if not line.strip() or not line[0].isspace():
            break
        # A plain continuation belongs to the same usage form.
        if line.lstrip().startswith("-") or re.match(r"\s*[A-Za-z]", line):
            return []
        usage.append((number, 0, line))
    aliased = {}
    for flag in catalog["flags"]:
        spellings = {alias["value"] for alias in flag["aliases"]}
        for spelling in spellings:
            aliased.setdefault(spelling, []).append(spellings)

    tokens = FLAG_TOKEN.findall(" ".join(line for _, _, line in usage))
    rules = []
    for row, start, literal in optional_choices(usage):
        number, offset, _ = usage[row]
        branches = literal[1:-1].split("|")
        spellings = [BRANCH_FLAG.fullmatch(branch).group(1) for branch in branches]
        groups = [aliased.get(spelling, []) for spelling in spellings]
        if any(len(group) != 1 for group in groups):
            continue
        aliases = [group[0] for group in groups]
        if any(sum(token in group for token in tokens) != 1 for group in aliases):
            continue
        if len(set().union(*aliases)) != sum(map(len, aliases)):
            continue
        rules.append(
            {
                "kind": "at_most_one",
                "options": spellings,
                "evidence": {
                    "line": number,
                    "start": offset + start,
                    "end": offset + start + len(literal),
                    "literal": literal,
                },
            }
        )
    return rules
