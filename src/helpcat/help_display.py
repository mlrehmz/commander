"""Read option evidence and show saved help.

The inspector never runs the indexed command."""

import re
from .command_forms import form_from_page
from .terminal_review import inspect_help
from .usage_rules import documented_conflicts


def flag_evidence(catalog, spelling):
    """Return arity, literal help, and line for one unambiguous flag."""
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


def page_rules(page):
    """Read saved option conflicts or derive them from the saved catalog."""
    if "usage_rules" in page:
        return page["usage_rules"]
    return documented_conflicts(page["catalog"])


def describe_rule(path, rule):
    """Format a documented option conflict with its source line."""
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
