"""Check a structured command plan and return argv plus help notes.

The compiler accepts only offered forms. It does not run the returned commands."""

from .usage_rules import documented_conflicts

# Keep the old import paths for existing Python callers.
from .command_forms import Option as Option
from .command_forms import Variant as Variant
from .command_forms import Form as Form
from .command_forms import docker_options as docker_options
from .command_forms import explicit_value_options as explicit_value_options
from .command_forms import explicit_switch_options as explicit_switch_options
from .command_forms import usage_rows as usage_rows
from .command_forms import parse_variant as parse_variant
from .command_forms import form_from_page as form_from_page
from .command_forms import form_help_notes as form_help_notes
from .command_forms import stdin_form as stdin_form
from .command_forms import terms as terms
from .command_forms import OPTIONAL_FILE as OPTIONAL_FILE
from .command_matching import select_forms as select_forms
from .command_matching import exact_phrase_forms as exact_phrase_forms
from .command_matching import model_catalog as model_catalog
from .command_matching import explicit_options as explicit_options
from .command_matching import inferred_options as inferred_options
from .command_matching import action_clauses as action_clauses
from .command_matching import requested_actions as requested_actions
from .command_matching import matches_action as matches_action
from .command_matching import check_action_coverage as check_action_coverage


def argument(value, *, allow_dash=False):
    """Require a printable argv item and guard leading-dash operands."""
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError("expected a nonempty printable argument")
    if not allow_dash and value.startswith("-") and value != "-":
        raise ValueError(
            "the model returned a positional argument starting with '-'; "
            "the indexed command form must document a '--' delimiter"
        )
    return value


def possible_variants(form, options):
    """Return usage forms whose selector flags agree with the chosen options."""
    selectors = frozenset().union(*(variant.selectors for variant in form.variants))
    selected = options.keys() & selectors
    return [
        variant
        for variant in form.variants
        if selected <= variant.selectors
        and (variant.free_options or options.keys() <= variant.selectors)
    ]


def matching_variant(form, options, count):
    """Find one complete form that accepts the options and operand count."""
    return next(
        (
            variant
            for variant in possible_variants(form, options)
            if variant.selectors <= options.keys()
            and count >= variant.minimum
            and (variant.maximum is None or count <= variant.maximum)
        ),
        None,
    )


def short_switch_cluster(value, form):
    """Expand a short cluster only when every letter is a documented switch."""
    if not value.startswith("-") or value.startswith("--") or value == "-":
        return ()
    flags = tuple(f"-{letter}" for letter in value[1:])
    if flags and all(name in form.options and not form.options[name].takes_value for name in flags):
        return flags
    return ()


def separate_switches(args, options, form):
    """Move documented switches out of the operand list."""
    operands, options = [], dict(options)
    for value in args:
        flags = ()
        if isinstance(value, str) and value.startswith("-") and value != "-":
            flags = (value,) if value in form.options else short_switch_cluster(value, form)
        if not flags:
            operands.append(value)
            continue
        for name in flags:
            if name in options:
                raise ValueError(f"duplicate option {name} for {' '.join(form.path)}")
            options[name] = None
    return operands, options


def collapse_option_aliases(options, catalog, path):
    """Keep one spelling when a plan repeats the same documented option."""
    for record in catalog.get("flags", []):
        aliases = [
            alias["value"] for alias in record.get("aliases", []) if alias["value"] in options
        ]
        if len(aliases) < 2:
            continue
        value = options[aliases[0]]
        if any(options[name] != value for name in aliases[1:]):
            spellings = ", ".join(aliases)
            raise ValueError(f"conflicting values for aliases {spellings} for {path}")
        canonical = next((name for name in aliases if name.startswith("--")), aliases[0])
        collapsed = {}
        inserted = False
        for name, option_value in options.items():
            if name in aliases:
                if not inserted:
                    collapsed[canonical] = value
                    inserted = True
            else:
                collapsed[name] = option_value
        options = collapsed
    return options


def compile_invocations(plan, pages, candidates, *, trailing_files=None):
    """Return validated argv lists and source help notes for a JSON plan.

    Reject unoffered paths, flags, conflicts, or invalid operand counts.
    The input plan is untrusted. This function never starts a process."""
    if not isinstance(plan, dict) or set(plan) != {"steps"}:
        raise ValueError("expected a structured command plan")
    steps = plan["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= 6:
        raise ValueError("expected one to six command steps")
    commands, notes = [], []
    for step in steps:
        if not isinstance(step, dict) or set(step) != {"path", "options", "args"}:
            raise ValueError("invalid command step")
        path, options, args = step["path"], step["options"], step["args"]
        if not isinstance(path, str) or path not in candidates:
            raise ValueError("command was not offered for this request")
        form = candidates[path]
        if not isinstance(options, dict) or not isinstance(args, list):
            raise ValueError("invalid options or positional arguments")
        args, options = separate_switches(args, options, form)
        options = collapse_option_aliases(options, pages[path]["catalog"], path)
        if form.one_option and len(options.keys() & form.one_option) != 1:
            raise ValueError(f"{path} requires exactly one of {', '.join(sorted(form.one_option))}")
        if len(args) < form.minimum or (form.maximum is not None and len(args) > form.maximum):
            raise ValueError(f"argument count does not match {form.usage}")
        variant = matching_variant(form, options, len(args))
        if form.variants and variant is None:
            raise ValueError(f"options and arguments do not match a documented form for {path}")
        for rule in documented_conflicts(pages[path]["catalog"]):
            if len(options.keys() & set(rule["options"])) > 1:
                raise ValueError(f"conflicting options for {path}")
        argv = list(form.path)
        notes.extend(form_help_notes(pages[path], form, usage=variant.usage if variant else None))
        for name, value in options.items():
            option = form.options.get(name)
            if option is None:
                raise ValueError(f"undocumented option {name!r} for {path}")
            if option.takes_value:
                value = argument(value, allow_dash=True)
                argv.extend((f"{name}={value}",) if option.attached else (name, value))
            elif value is not None:
                raise ValueError(f"{name} takes no argument")
            else:
                argv.append(name)
            notes.append(f"{name} — {option.description} (help line {option.line})")
        args = list(map(argument, args))
        files = (trailing_files or {}).get(path)
        if files and files <= set(args):
            if variant is None or not OPTIONAL_FILE.search(variant.usage):
                raise ValueError(f"the selected usage form does not accept input files for {path}")
            operands = [value for value in args if value not in files]
            if len(operands) < variant.minimum:
                raise ValueError(f"input files cannot replace the required operands for {path}")
            args = operands + [value for value in args if value in files]
        argv.extend(args)
        commands.append(argv)
    return commands, notes


def plan_text(value):
    """Require nonblank printable text from an untrusted model value."""
    if not isinstance(value, str) or not value.strip() or any(not c.isprintable() for c in value):
        raise ValueError("expected a nonempty printable argument")
    return value
