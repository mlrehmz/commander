"""Select catalog context, ask for a plan, and check every returned step.

The local model sees selected help. It cannot call or search the catalog itself."""

import json
import re
from . import model_client
from .model_prompts import catalog_system_prompt
from .command_matching import (
    action_clauses,
    check_action_coverage,
    exact_phrase_forms,
    matches_action,
    requested_actions,
    select_forms,
)
from .command_forms import stdin_form
from .command_execution import review_invocations
from .invocations import compile_invocations, plan_text, separate_switches
from .planning_context import QUOTED_VALUE, check_paths, invocation_choices
from .request_routing import check_unconditional_request, workflow_parts
from .terminal_progress import TerminalProgress, progress


def _select_choices(request, pages, tool, ordered, links):
    """Build one choice group for each recognized instruction."""
    slots = {}
    clauses = action_clauses(request) if tool == "docker" and not ordered else []
    actions = requested_actions(request) if clauses else []
    if ordered:
        for position, (clause, name) in enumerate(ordered, 1):
            forms = exact_phrase_forms(clause, select_forms(clause, pages, name))
            if not forms:
                raise ValueError(f"no documented invocation form matched step {position}: {clause}")
            piped_input = position > 1 and links[position - 2] == "|"
            if piped_input:
                requested_flags = set(
                    re.findall(
                        r"(?<!\S)(?:--[\w-]+|-[a-zA-Z0-9])(?=\s|[=,.;!?]|$)",
                        QUOTED_VALUE.sub(" ", clause),
                    )
                )
                forms = {
                    path: sink
                    for path, form in forms.items()
                    if (sink := stdin_form(form, pages[path])) is not None
                    and requested_flags <= sink.options.keys()
                }
                if not forms:
                    raise ValueError(f"step {position} has no documented standard input form")
            slots[f"step_{position}"] = (
                clause,
                invocation_choices(clause, forms, piped_input=piped_input),
            )
    elif 2 <= len(clauses) <= 6 and all(action for action, _ in clauses):
        for position, (action, clause) in enumerate(clauses, 1):
            forms = {
                path: form
                for path, form in select_forms(clause, pages, tool).items()
                if matches_action(action, path)
            }
            if not forms:
                slots.clear()
                break
            slots[f"step_{position}"] = (clause, invocation_choices(request, forms, bind=False))

    if slots:
        groups = [choices for _, choices in slots.values()]
    else:
        if len(clauses) > 1 or workflow_parts(request)[1]:
            raise ValueError("could not assign a documented command to every requested step")
        forms = exact_phrase_forms(request, select_forms(request, pages, tool))
        groups = [invocation_choices(request, forms)]
    return slots, groups, actions


def _request_contract(slots, groups, actions, *, ordered):
    """Return the model instructions and its allowed JSON shape."""
    steps_schema = {
        "type": "array",
        "items": {"oneOf": list(groups[0].specs.values())},
        "maxItems": 1,
    }
    catalog_context = groups[0].context
    example = '{"steps":[{"path":"tool action","args":["input"],"options":{}}],"question":""}'
    if slots:
        steps_schema = {
            "type": "object",
            "properties": {
                key: {"oneOf": list(choices.specs.values())} for key, (_, choices) in slots.items()
            },
            "required": list(slots),
            "additionalProperties": False,
        }
        catalog_context = {
            key: {"instruction": clause, "catalog": choices.context}
            for key, (clause, choices) in slots.items()
        }
        example = json.dumps(
            {
                "steps": {
                    key: {"path": "tool action", "args": ["input"], "options": {}} for key in slots
                },
                "question": "",
            },
            separators=(",", ":"),
        )
    schema = {
        "type": "object",
        "properties": {
            "steps": steps_schema,
            "question": {"type": "string", "maxLength": 100},
        },
        "required": ["steps", "question"],
        "additionalProperties": False,
    }
    prompt_catalog = (
        {key: choices.context for key, (_, choices) in slots.items()}
        if ordered
        else catalog_context
    )
    system = catalog_system_prompt(
        prompt_catalog,
        example=example,
        actions=actions,
        ordered=bool(ordered),
        generated=any(choices.generated_args for choices in groups),
    )
    return system, schema


def _compile_steps(steps, slots, groups, pages, links, actions):
    """Reject changed inputs, missing actions, and unoffered options."""
    if slots:
        if not isinstance(steps, dict) or steps.keys() != slots.keys():
            raise ValueError("model plan omitted an instruction")
        steps = [steps[key] for key in slots]
    elif not isinstance(steps, list) or len(steps) != 1:
        raise ValueError("expected one command for a request without recognized ordered steps")
    commands, notes = [], []
    progress("Checking proposed arguments and options against indexed help")
    for position, (step, choices) in enumerate(zip(steps, groups, strict=True)):
        piped_input = position > 0 and bool(links) and links[position - 1] == "|"
        try:
            valid, explanations = compile_invocations(
                {"steps": [step]}, pages, choices.forms, trailing_files=choices.trailing_files
            )
        except ValueError as exc:
            if piped_input:
                raise ValueError(
                    f"invalid standard input command for step {position + 1}: {exc}"
                ) from exc
            raise
        path = step["path"]
        operands, options = separate_switches(step["args"], step["options"], choices.forms[path])
        bindings = choices.bindings.get(path, {})
        if any(name not in options or options[name] != value for name, value in bindings.items()):
            raise ValueError("model did not preserve the explicitly supplied options")
        check_paths(
            choices.request,
            [arg for arg in operands if arg not in choices.generated_args.get(path, set())],
        )
        if len(operands) < choices.specs[path]["properties"]["args"][
            "minItems"
        ] or not choices.required_args.get(path, set()).issubset(operands):
            raise ValueError("model omitted the requested input")
        for name, value in options.items():
            if name not in choices.context[path]["options"]:
                raise ValueError(f"option {name} was not offered for this request")
            if value is not None and bindings.get(name) != value:
                check_paths(choices.request, [value])
        commands.extend(valid)
        if piped_input:
            notes.append(
                f"Step {position + 1} reads the previous command's output on standard input."
            )
        notes.extend(explanations)
    check_action_coverage(actions, steps)
    return commands, notes


def catalog_preview(request, pages, tool, port, *, cache_prompt, ordered=(), links=(), run=False):
    """Build, validate, and review one catalog-based request.

    Select context before the local model call. Every model step must use
    an offered form and preserve the request's inputs. Execution uses the
    shared confirmation boundary only when run=True."""
    check_unconditional_request(request)
    progress("Searching indexed help for matching command forms")

    slots, groups, actions = _select_choices(request, pages, tool, ordered, links)
    system, schema = _request_contract(slots, groups, actions, ordered=ordered)
    form_count = sum(len(choices.forms) for choices in groups)
    progress(f"Found {form_count} documented command form(s); preparing a constrained plan")
    with TerminalProgress().waiting(f"Planning from {form_count} indexed command form(s)"):
        plan = model_client.request_plan(request, system, schema, port, cache_prompt=cache_prompt)
    if not isinstance(plan, dict) or set(plan) != {"steps", "question"}:
        raise ValueError("model response was not a command plan")
    if not plan["steps"]:
        print(f"Clarification needed — {plan_text(plan['question'])}")
        return 1
    if plan["question"] != "":
        raise ValueError("model returned both command steps and a question")
    commands, notes = _compile_steps(plan["steps"], slots, groups, pages, links, actions)
    return review_invocations(commands, notes, links=links, run=run)
