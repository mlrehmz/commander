"""Build constrained planning inputs from a request and documented forms."""

from collections import Counter
from dataclasses import dataclass
import re

from .command_forms import OPTIONAL_FILE, terms
from .invocations import possible_variants
from .command_matching import (
    explicit_options,
    inferred_options,
    model_catalog,
)

QUOTED_VALUE = re.compile(r"""(?<!\w)(?:"([^"\n]*)"|'([^'\n]*)')""")


def literal_count(request, value):
    """Count exact user input mentions outside longer words and paths."""
    matcher = rf"""(?<![^\s"'`“]){re.escape(value)}(?=$|[\s"'`”]|[,.!?](?=\s|$))"""
    return sum(1 for _ in re.finditer(matcher, request))


def sed_replacement(request):
    """Build the supported literal sed substitution from the request.

    Escape dots and replacement markers so user text keeps its meaning."""
    match = re.search(
        r"\breplace\s+(?:every|all)\s+occurrences?\s+of\s+([\w.-]+)\s+"
        r"with\s+([\w.-]+)\s+in\s+(?:the\s+file\s+)?([\w./-]+)",
        QUOTED_VALUE.sub(" ", request),
        re.I,
    )
    if match is None:
        return None
    old, new, _ = match.groups()

    def escape(value):
        return value.replace("\\", r"\\").replace("/", r"\/")

    replacement = escape(new).replace("&", r"\&")
    pattern = escape(old).replace(".", r"\.")
    return f"s/{pattern}/{replacement}/g"


def check_paths(request, paths):
    """Reject input values the user did not supply or repeated too often."""
    for path, uses in Counter(paths).items():
        mentions = literal_count(request, path)
        if not mentions:
            raise ValueError(f"model suggested a path absent from the request: {path}")
        if uses > mentions:
            raise ValueError(f"model repeated an input beyond what the request supplied: {path}")


@dataclass
class InvocationChoices:
    """Candidate forms, model schema, and checks for a single instruction."""

    request: str
    forms: dict
    bindings: dict
    context: dict
    specs: dict
    required_args: dict
    generated_args: dict
    trailing_files: dict


def invocation_choices(request, forms, *, bind=True, piped_input=False):
    """Bind user inputs and narrow the model schema to documented choices."""
    if not forms:
        raise ValueError("no documented invocation form matched the request")
    bound_forms = {}
    if bind:
        for path, form in forms.items():
            values = explicit_options(request, form)
            inferred = inferred_options(request, form)
            for name, value in inferred.items():
                if name in values and values[name] != value:
                    raise ValueError(f"conflicting requested values for {name}")
                values[name] = value
            bound_forms[path] = values
    explicit_names = {name for values in bound_forms.values() for name in values}
    if explicit_names:
        forms = {
            path: form for path, form in forms.items() if bound_forms[path].keys() == explicit_names
        }
        if not forms:
            raise ValueError("no single documented command accepts the requested options")
    # Quoted values are copied as written. A sentence-ending dot is punctuation.
    unquoted = re.sub(r"\.(?=\s|$)", " ", QUOTED_VALUE.sub(" ", request))
    literals = sorted(
        {double or single for double, single in QUOTED_VALUE.findall(request) if double or single}
        | set(
            re.findall(
                r"(?<![\w./:-])(?:/[\w.-]+(?:/[\w.-]+)*|[\w.-]+(?:/[\w.-]+)+(?::[\w.-]+)?"
                r"|[\w.-]+:[\w.-]+|[\w-]+(?:\.[\w-]+)+)"
                r"(?![\w./:-])",
                unquoted,
            )
        )
    )
    generated_args = {}
    for path in forms:
        script = sed_replacement(request) if path == "sed" else None
        if script:
            generated_args[path] = {script}
            literals.append(script)
    literals = sorted(set(literals))
    if explicit_names:
        option_only = set.intersection(
            *(
                {
                    value
                    for value in bound_forms[path].values()
                    if literal_count(request, value) <= 1
                }
                for path in forms
            )
        )
        literals = [value for value in literals if value not in option_only]
    vocabulary = unquoted
    if literals:
        terms_pattern = "|".join(map(re.escape, sorted(literals, key=len, reverse=True)))
        vocabulary = re.sub(rf"(?<![\w./-])(?:{terms_pattern})(?![\w/-])", " ", vocabulary)
    context = model_catalog(vocabulary, forms)
    vocabulary_words = terms(vocabulary)
    for path, form in forms.items():
        bindings = bound_forms.get(path, {})
        bound_lines = {form.options[name].line for name in bindings}
        bound_words = set().union(*(terms(name) for name in bindings))
        for name in list(context[path]["options"]):
            names = terms(name)
            qualifiers = names - bound_words
            if name not in bindings and (
                form.options[name].line in bound_lines
                or (
                    form.options[name].takes_value
                    and names & bound_words
                    and qualifiers
                    and not qualifiers & vocabulary_words
                )
            ):
                del context[path]["options"][name]
        for name in bindings:
            context[path]["options"][name] = [True, form.options[name].description[:64]]
    item = {"enum": literals} if literals else {"type": "string"}
    literal_limit = sum(literal_count(request, value) for value in literals)
    step_forms = {}
    required_args = {}
    trailing_files = {}
    for path, form in forms.items():
        bindings = bound_forms.get(path, {})
        variants = possible_variants(form, bindings)
        if form.variants and not variants:
            raise ValueError(f"options do not match a documented form for {path}")
        minimum = min((variant.minimum for variant in variants), default=form.minimum)
        maxima = [variant.maximum for variant in variants]
        maximum = None if None in maxima else max(maxima, default=form.maximum)
        file_variants = [variant for variant in variants if OPTIONAL_FILE.search(variant.usage)]
        if file_variants:
            files = {
                value
                for value in literals
                if re.search(
                    rf"""\b(?:from|in|on|encode|decode|read|format|convert)\s+"""
                    rf"""(?:the file\s+)?["']?{re.escape(value)}(?=$|[\s"'.,!?])""",
                    request,
                    re.I,
                )
            }
            if files and piped_input:
                raise ValueError("a pipe receiver must use standard input instead of a named file")
            if files and (maximum is None or minimum + len(files) <= maximum):
                minimum += len(files)
                required_args[path] = files
                trailing_files[path] = files
                selectors = set().union(*(variant.selectors for variant in variants))
                file_selectors = set().union(*(variant.selectors for variant in file_variants))
                for name in selectors - file_selectors:
                    context[path]["options"].pop(name, None)
                context[path]["usage"] = file_variants[0].usage
                if len(form.variants) > 1:
                    context[path]["forms"] = [variant.usage for variant in file_variants]
        if path in generated_args:
            required_args[path] = required_args.get(path, set()) | generated_args[path]
        args_schema = {"type": "array", "items": item, "minItems": minimum}
        if maximum is not None:
            args_schema["maxItems"] = maximum
        if literal_limit and literal_limit >= minimum:
            args_schema["maxItems"] = min(literal_limit, args_schema.get("maxItems", literal_limit))
        option_properties = {
            name: (
                {"const": bindings[name]}
                if name in bindings
                else {"type": "string" if option.takes_value else "null"}
            )
            for name, option in form.options.items()
            if name in context[path]["options"]
        }
        options_schema = {
            "type": "object",
            "properties": option_properties,
            "required": list(bindings),
            "additionalProperties": False,
        }
        if form.one_option:
            modes = bindings.keys() & form.one_option or option_properties.keys() & form.one_option
            if not modes or len(bindings.keys() & form.one_option) > 1:
                raise ValueError(f"{path} needs exactly one documented selection mode")
            options_schema = {
                "oneOf": [
                    {
                        **options_schema,
                        "properties": {
                            name: spec
                            for name, spec in option_properties.items()
                            if name == mode or name not in form.one_option
                        },
                        "required": sorted(bindings.keys() | {mode}),
                    }
                    for mode in sorted(modes)
                ]
            }
        step_forms[path] = {
            "type": "object",
            "properties": {
                "path": {"const": path},
                "args": args_schema,
                "options": options_schema,
            },
            "required": ["path", "args", "options"],
            "additionalProperties": False,
        }
    return InvocationChoices(
        request,
        forms,
        bound_forms,
        context,
        step_forms,
        required_args,
        generated_args,
        trailing_files,
    )
