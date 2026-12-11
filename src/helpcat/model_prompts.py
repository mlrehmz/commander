"""Build the system text sent to the local command model.

The catalog argument is selected before the model call. These builders do not
read files, search catalogs, or call the model.
"""

import json

GIT_INSTRUCTIONS = (
    "Return a JSON plan using only catalog commands and flags. "
    'Short status: {"steps":[{"command":"status","options":{"--short":null},"paths":[]}]}. '
    "Use one step, or two steps for add followed by commit. "
    "For add, copy each requested filename into paths. "
    "For commit, copy the requested message into options under -m. "
    "Use null for valueless flags and empty paths for other commands. "
    "Use -A only for an explicit request to stage everything, with no paths. "
    'For unclear requests ask a specific question, e.g. {"question":"Which file should I stage?"}. '
    "Catalog: "
)

ORDERED_INSTRUCTIONS = (
    "Return JSON. Map step_1, step_2, etc. to the instructions in order. "
    "Use the catalog path, exact inputs, and only the requested options. "
    "A switch maps to null. Include every named input file for its step. "
    "Leave question empty for a complete plan. Catalog: "
)

CATALOG_INSTRUCTIONS = (
    "Return JSON, not prose. For a clear request fill steps, in order, and leave question empty. "
    "Example shape: {example}. "
    "Use the full catalog key as path. Copy input values verbatim. "
    "Options map flag names to null for switches or to the user-supplied string value. "
    "Include any option needed for the requested output format or mode. "
    "Leave unrelated options out and include every input file requested for each step. "
    "{generated_script_note}"
    "Use a documented switch that handles cleanup as part of an operation when available. "
    "If information is missing, use empty steps and ask one short question. "
    "Your plan must cover the requested actions in order: {actions}. Catalog: "
)

GENERATED_SCRIPT_NOTE = (
    "Use the supplied sed substitution expression and keep it before input files. "
)


def git_system_prompt(supported):
    """Append the allowed Git commands and their saved flag descriptions."""
    catalog = {
        command: {flag: info[0] for flag, info in options.items()}
        for command, options in supported.items()
    }
    return GIT_INSTRUCTIONS + json.dumps(catalog)


def catalog_system_prompt(catalog, *, example="", actions=(), ordered=False, generated=False):
    """Fill one catalog prompt template with already selected context."""
    prefix = (
        ORDERED_INSTRUCTIONS
        if ordered
        else CATALOG_INSTRUCTIONS.format(
            example=example,
            actions=", ".join(actions),
            generated_script_note=GENERATED_SCRIPT_NOTE if generated else "",
        )
    )
    return prefix + json.dumps(catalog, separators=(",", ":"))
