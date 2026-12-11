import json
import sys

import pytest

from helpcat.commander import main, review_invocations
from helpcat import parse_help
from helpcat.engines import load_engine
from helpcat.planning_context import sed_replacement
from helpcat.invocations import (
    check_action_coverage,
    compile_invocations,
    form_from_page,
    inferred_options,
    model_catalog,
    requested_actions,
    stdin_form,
)


def page(path, usage, detail=""):
    source = f"Usage: {path} {usage}\n\n{detail}"
    return {
        "catalog": {"command_path": path.split(), "source": {"canonical_text": source}, "flags": []}
    }


def preview_request(args):
    args = list(args)
    if "::" in args:
        args.insert(args.index("::") + 1, "--preview")
    elif args and args[0] == "--catalog":
        args[2:2] = ["::", "--preview"]
    else:
        args[:0] = ["::", "--preview"]
    return main(args)


def test_compile_using_documented_forms_and_reject_unknown_inputs():
    pages = {
        "docker pull": page("docker pull", "[OPTIONS] NAME[:TAG|@DIGEST]", "Download an image"),
        "docker run": page(
            "docker run",
            "[OPTIONS] IMAGE [COMMAND] [ARG...]",
            "Run a container\n\nOptions:\n      --rm    Automatically remove the container\n",
        ),
    }
    forms = {key: form_from_page(p) for key, p in pages.items()}
    reference = "docker.io/library/hello-world:latest"
    plan = {
        "steps": [
            {"path": "docker pull", "options": {}, "args": [reference]},
            {"path": "docker run", "options": {"--rm": None}, "args": [reference]},
        ]
    }
    assert compile_invocations(plan, pages, forms)[0] == [
        ["docker", "pull", reference],
        ["docker", "run", "--rm", reference],
    ]
    plan["steps"][1]["options"]["--privileged"] = None
    with pytest.raises(ValueError, match="undocumented option"):
        compile_invocations(plan, pages, forms)
    del plan["steps"][1]["options"]["--privileged"]
    plan["steps"][0]["args"] = []
    with pytest.raises(ValueError, match="argument count"):
        compile_invocations(plan, pages, forms)


def test_option_values_may_begin_with_a_dash_but_positional_args_may_not():
    entry = page(
        "docker build",
        "[OPTIONS] PATH",
        "Options:\n      --label string  Add a label to the image\n",
    )
    form = form_from_page(entry)
    plan = {
        "steps": [{"path": "docker build", "options": {"--label": "-draft=yes"}, "args": ["."]}]
    }

    assert compile_invocations(plan, {"docker build": entry}, {"docker build": form})[0] == [
        ["docker", "build", "--label", "-draft=yes", "."]
    ]

    plan["steps"][0]["args"] = ["-draft"]
    with pytest.raises(ValueError, match="positional argument starting with '-'"):
        compile_invocations(plan, {"docker build": entry}, {"docker build": form})


def test_compile_splits_documented_short_option_clusters():
    entry = page(
        "ls",
        "[OPTION]... [FILE]...",
        "List information about the FILEs.",
    )
    entry["catalog"]["source"]["canonical_text"] += (
        "\nOptions:\n  -l, --long    use a long listing\n  -a, --all     include hidden entries\n"
    )
    form = form_from_page(entry)
    plan = {"steps": [{"path": "ls", "options": {}, "args": ["-la"]}]}
    assert compile_invocations(plan, {"ls": entry}, {"ls": form})[0] == [["ls", "-l", "-a"]]
    assert form.options["-a"].description == "include hidden entries"


def test_compile_collapses_aliases_for_the_same_option():
    catalog = parse_help(
        "Usage: ls [OPTION]... [FILE]...\n\nOptions:\n"
        "  -a, --all  do not ignore entries starting with .\n",
        command_path=["ls"],
        engine=load_engine(),
    )
    entry = {"catalog": catalog}
    form = form_from_page(entry)
    for options, args in (
        ({"--all": None, "-a": None}, []),
        ({"--all": None}, ["-a"]),
    ):
        plan = {"steps": [{"path": "ls", "args": args, "options": options}]}
        assert compile_invocations(plan, {"ls": entry}, {"ls": form})[0] == [["ls", "--all"]]

    plan = {"steps": [{"path": "ls", "args": [], "options": {"--all": None, "-a": "x"}}]}
    with pytest.raises(ValueError, match="conflicting values for aliases"):
        compile_invocations(plan, {"ls": entry}, {"ls": form})


def test_run_requires_confirmation_before_executing_indexed_command(tmp_path, monkeypatch, capsys):
    catalog = tmp_path / "wc.json"
    catalog.write_text(
        json.dumps({"pages": {"wc": page("wc", "[OPTION]... [FILE]...", "Count lines.")}})
    )
    executed = []
    monkeypatch.setattr("helpcat.commander.sys.stdin.isatty", lambda: True)
    monkeypatch.setattr(
        "helpcat.commander.subprocess.run",
        lambda command, **kwargs: executed.append((command, kwargs))
        or type("Result", (), {"returncode": 0})(),
    )
    monkeypatch.setattr(
        "helpcat.model_client.request_plan",
        lambda *args, **kwargs: {
            "steps": [{"path": "wc", "options": {}, "args": ["file.txt"]}],
            "question": "",
        },
    )
    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert main(["--catalog", str(catalog), "Use wc on file.txt"]) == 2
    assert executed == []
    assert "terminal" in capsys.readouterr().err

    monkeypatch.setattr("helpcat.commander.sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert main(["--catalog", str(catalog), "run", "Use wc on file.txt"]) == 0
    assert executed == []
    capsys.readouterr()

    monkeypatch.setattr("builtins.input", lambda _: "y")
    assert main(["--catalog", str(catalog), "Use wc on file.txt"]) == 0
    assert executed == [(["wc", "file.txt"], {"check": False})]
    assert "Command validated against indexed help" in capsys.readouterr().err


def test_catalog_rejects_unoffered_switch_in_model_operands(tmp_path, monkeypatch, capsys):
    target = tmp_path / "ls.json"
    entry = {
        "catalog": parse_help(
            "Usage: ls [OPTION]... [FILE]...\n\nOptions:\n  -a, --all  Include hidden entries.\n",
            command_path=("ls",),
            engine=load_engine(),
        )
    }
    assert "--all" in form_from_page(entry).options
    target.write_text(json.dumps({"pages": {"ls": entry}}))
    monkeypatch.setattr(
        "helpcat.model_client.request_plan",
        lambda *args, **kwargs: {
            "steps": [{"path": "ls", "options": {}, "args": ["--all", "notes.txt"]}],
            "question": "",
        },
    )
    assert preview_request(["--catalog", str(target), "Use ls on notes.txt"]) == 2
    captured = capsys.readouterr()
    assert "option --all was not offered" in captured.err
    assert not captured.out


def test_confirmed_pipeline_propagates_producer_failure(tmp_path, monkeypatch):
    marker = tmp_path / "ran"
    monkeypatch.setattr("helpcat.command_execution.confirm_run", lambda: True)
    commands = [
        [sys.executable, "-c", "raise SystemExit(7)"],
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        [
            sys.executable,
            "-c",
            "from pathlib import Path; import sys; Path(sys.argv[1]).touch()",
            str(marker),
        ],
    ]
    assert review_invocations(commands, [], links=("|", "&&"), run=True) == 7
    assert not marker.exists()


def test_help_evidence_cannot_move_the_terminal_cursor(monkeypatch, capsys):
    monkeypatch.setattr("helpcat.commander.sys.stdout.isatty", lambda: True)
    monkeypatch.setenv("NO_COLOR", "1")
    review_invocations([["wc", "notes.txt"]], ["Read a file.\x1b[2J\rAnother command"])
    output = capsys.readouterr().out
    assert "\x1b" not in output and "\r" not in output
    assert "Read a file." in output


def test_sed_replacement_treats_the_search_text_as_literal():
    request = "Replace every occurrence of old.txt with new.txt in data.txt using sed."
    assert sed_replacement(request) == r"s/old\.txt/new.txt/g"


def test_unseen_command_leaf_uses_catalog_through_cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "docker.json"
    path.write_text(
        json.dumps(
            {
                "pages": {
                    "docker image inspect": page(
                        "docker image inspect",
                        "[OPTIONS] IMAGE [IMAGE...]",
                        "Display detailed information on images",
                    )
                }
            }
        )
    )
    request = "Inspect the Docker image alpine:3.20"

    def model(prompt, system, schema, port, *, cache_prompt):
        assert "docker image inspect" in system
        assert prompt == request
        assert schema["properties"]["steps"]["maxItems"] == 1
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["path"] == {"const": "docker image inspect"}
        assert form["properties"]["args"] == {
            "type": "array",
            "items": {"enum": ["alpine:3.20"]},
            "minItems": 1,
            "maxItems": 1,
        }
        return {
            "steps": [{"path": "docker image inspect", "options": {}, "args": ["alpine:3.20"]}],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["--catalog", str(path), request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "docker image inspect alpine:3.20"
    assert (
        preview_request(
            ["--catalog", str(path), "::", "--tool", "docker", request + " only if it exists"]
        )
        == 2
    )
    assert "conditional workflows" in capsys.readouterr().err

    def repeated_model(prompt, system, schema, port, *, cache_prompt):
        result = model(prompt, system, schema, port, cache_prompt=cache_prompt)
        result["steps"] *= 2
        return result

    monkeypatch.setattr("helpcat.model_client.request_plan", repeated_model)
    assert preview_request(["--catalog", str(path), request]) == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "expected one command" in result.err


def test_lifecycle_coverage_distinguishes_container_and_image_cleanup():
    actions = requested_actions(
        "Pull hello-world, then run it and remove the container after it exits."
    )
    steps = [{"path": "docker pull", "options": {}}]
    with pytest.raises(ValueError, match="omitted the requested run"):
        check_action_coverage(actions, steps)
    steps.append({"path": "docker run", "options": {"--rm": None}})
    check_action_coverage(actions, steps)
    with pytest.raises(ValueError, match="omitted the requested remove image"):
        check_action_coverage([*actions, "remove image"], steps)


def test_multiple_explicit_instructions_get_independent_required_slots(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "docker.json"
    path.write_text(
        json.dumps(
            {
                "pages": {
                    "docker pull": page(
                        "docker pull", "[OPTIONS] NAME[:TAG|@DIGEST]", "Download an image"
                    ),
                    "docker image inspect": page(
                        "docker image inspect", "[OPTIONS] IMAGE [IMAGE...]", "Inspect an image"
                    ),
                }
            }
        )
    )
    request = "Pull alpine:3.20 from Docker Hub, then inspect the Docker image alpine:3.20."
    slots = {
        "step_1": {"path": "docker pull", "args": ["alpine:3.20"], "options": {}},
        "step_2": {"path": "docker image inspect", "args": ["alpine:3.20"], "options": {}},
    }

    def model(prompt, system, schema, port, *, cache_prompt):
        steps = schema["properties"]["steps"]
        assert steps["required"] == ["step_1", "step_2"]
        for key, step in slots.items():
            variants = steps["properties"][key]["oneOf"]
            assert [v["properties"]["path"]["const"] for v in variants] == [step["path"]]
        return {"steps": slots, "question": ""}

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["--catalog", str(path), request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "docker pull alpine:3.20 && docker image inspect alpine:3.20"
    )


def test_imported_tool_plans_from_help_and_preserves_catalog_on_mismatch(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    help_file = tmp_path / "help.txt"
    help_file.write_text(
        "Show the cache directory\n\nUsage: uv cache dir [OPTIONS]\n\n"
        "Cache options:\n      --cache-dir <CACHE_DIR>  Path to the cache directory\n"
    )
    path = tmp_path / "commander" / "uv.json"
    assert main(["index", "uv", "cache", "dir", "--help-file", str(help_file)]) == 0
    original = path.read_bytes()
    assert main(["index", "uv", "python", "dir", "--help-file", str(help_file)]) == 2
    assert path.read_bytes() == original
    assert "does not document" in capsys.readouterr().err

    def model(prompt, system, schema, port, *, cache_prompt):
        assert "uv cache dir" in system
        return {
            "steps": [{"path": "uv cache dir", "options": {}, "args": []}],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["Show where uv stores its cache"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "uv cache dir"
    help_file.write_text(help_file.read_text().replace("uv cache dir", "uv python dir"))
    assert main(["index", "uv", "python", "dir", "--help-file", str(help_file)]) == 0
    capsys.readouterr()

    def bound_model(prompt, system, schema, port, *, cache_prompt):
        specs = schema["properties"]["steps"]["items"]["oneOf"]
        assert len(specs) == 2
        for spec in specs:
            options = spec["properties"]["options"]
            assert options["required"] == ["--cache-dir"]
            assert options["properties"]["--cache-dir"] == {"const": "/tmp/my cache"}
        return {
            "steps": [
                {
                    "path": "uv cache dir",
                    "options": {"--cache-dir": "/tmp/my cache"},
                    "args": [],
                }
            ],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", bound_model)
    assert (
        preview_request(['Use uv to show where its cache lives with --cache-dir "/tmp/my cache"'])
        == 0
    )
    assert capsys.readouterr().out.splitlines()[0] == "uv cache dir --cache-dir '/tmp/my cache'"

    def only_named_form(prompt, system, schema, port, *, cache_prompt):
        assert schema["properties"]["steps"]["maxItems"] == 1
        [spec] = schema["properties"]["steps"]["items"]["oneOf"]
        assert spec["properties"]["path"] == {"const": "uv cache dir"}
        return {
            "steps": [
                {"path": "uv cache dir", "options": {"--cache-dir": "/tmp/test"}, "args": []}
            ],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", only_named_form)
    assert preview_request(["Use uv to show the cache directory with --cache-dir /tmp/test"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "uv cache dir --cache-dir /tmp/test"


def test_root_command_from_gnu_usage_with_repeatable_options():
    pages = {"base64": page("base64", "[OPTION]... [FILE]", "Encode a file")}
    form = form_from_page(pages["base64"])
    assert form is not None
    assert (form.minimum, form.maximum) == (0, 1)
    plan = {"steps": [{"path": "base64", "options": {}, "args": ["README.md"]}]}
    assert compile_invocations(plan, pages, {"base64": form})[0] == [["base64", "README.md"]]


def test_help_parser_reads_bare_metavars_and_optional_dash_forms():
    entry = page("head", "[OPTION]... [FILE]...", "Print the first ten lines")
    entry["catalog"]["source"]["canonical_text"] = (
        "Usage: head [OPTION]... [FILE]...\n\n"
        "Options:\n  -n, --lines=[-]NUM         print the first NUM lines\n"
    )
    form = form_from_page(entry)
    assert form.options["-n"].takes_value
    assert not form.options["-n"].attached
    assert form.options["--lines"].takes_value
    assert form.options["--lines"].attached
    assert inferred_options("Show the first 5 lines of data.txt", form) == {"--lines": "5"}


def test_value_option_description_can_follow_its_declaration():
    entry = page("head", "[OPTION]... [FILE]...", "Print the first ten lines")
    entry["catalog"]["source"]["canonical_text"] = (
        "Usage: head [OPTION]... [FILE]...\n\nOptions:\n"
        "  -n, --lines=[-]NUM\n"
        "         print the first NUM lines\n"
    )
    form = form_from_page(entry)
    assert form.options["--lines"].description == "print the first NUM lines"
    assert inferred_options("Show the first 5 lines of data.txt", form) == {"--lines": "5"}


def test_missing_catalog_flag_can_be_read_from_explicit_help_declaration():
    entry = page(
        "uv cache dir",
        "[OPTIONS]",
        "Show the cache directory\n\nCache options:\n"
        "      --cache-dir <CACHE_DIR>  Path to the cache directory\n"
        "\nExamples:\n      --example <VALUE>  Illustrative option, not a declaration\n",
    )
    form = form_from_page(entry)
    assert form.options["--cache-dir"].takes_value
    assert "--example" not in form.options
    source = entry["catalog"]["source"]["canonical_text"].splitlines()
    assert "--cache-dir <CACHE_DIR>" in source[form.options["--cache-dir"].line - 1]


@pytest.mark.parametrize(
    ("path", "usage", "options", "args", "tail"),
    [
        (
            "jq",
            "[options] <jq filter> [file...]\n"
            "\tjq [options] --args <jq filter> [strings...]\n"
            "\tjq [options] --jsonargs <jq filter> [JSON_TEXTS...]",
            {"--args": None},
            [".", "alpha"],
            ["--args", ".", "alpha"],
        ),
        (
            "wc",
            "[OPTION]... [FILE]...\n  or: wc [OPTION]... --files0-from=F",
            {"--files0-from": "/tmp/list"},
            [],
            ["--files0-from=/tmp/list"],
        ),
    ],
)
def test_compile_uses_selected_synopsis(path, usage, options, args, tail):
    pages = {path: page(path, usage)}
    form = form_from_page(pages[path])
    step = {"path": path, "options": options, "args": args}
    commands, notes = compile_invocations({"steps": [step]}, pages, {path: form})
    assert commands == [[path, *tail]]
    assert form.variants[1].usage in notes[0]
    assert "help line 2" in notes[1]
    if path == "jq":
        step["options"]["--jsonargs"] = None
    else:
        step["args"] = ["other.txt"]
    with pytest.raises(ValueError, match="do not match a documented form"):
        compile_invocations({"steps": [step]}, pages, {path: form})


def test_files_from_usage_constrains_model_argument_count(tmp_path, monkeypatch, capsys):
    path = tmp_path / "wc.json"
    path.write_text(
        json.dumps(
            {
                "pages": {
                    "wc": page("wc", "[OPTION]... [FILE]...\n  or: wc [OPTION]... --files0-from=F")
                }
            }
        )
    )

    def model(prompt, system, schema, port, *, cache_prompt):
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["args"]["maxItems"] == 0
        return {
            "steps": [{"path": "wc", "options": {"--files0-from": "/tmp/list"}, "args": []}],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert (
        preview_request(
            ["--catalog", str(path), "::", "--tool", "wc", "Use wc with --files0-from=/tmp/list"]
        )
        == 0
    )
    assert capsys.readouterr().out.splitlines()[0] == "wc --files0-from=/tmp/list"


def test_catalog_option_with_alias_only_declaration_is_a_switch():
    entry = page(
        "wc",
        "[OPTION]... [FILE]...",
        "Print file counts.\n  -l, --lines\n         print the newline counts",
    )
    entry["catalog"]["flags"] = [
        {
            "aliases": [{"value": "--lines", "evidence": [{"line": 4}]}],
            "arity": None,
            "description": {
                "literal": "print the newline counts\n--words\nprint the word counts",
                "evidence": [{"line": 5}],
            },
        }
    ]
    form = form_from_page(entry)
    plan = {"steps": [{"path": "wc", "options": {"--lines": None}, "args": ["config.json"]}]}
    commands, notes = compile_invocations(plan, {"wc": entry}, {"wc": form})
    assert commands == [["wc", "--lines", "config.json"]]
    assert notes[-1] == "--lines — print the newline counts (help line 4)"


def test_quoted_filter_with_embedded_quotes_is_a_single_operand(tmp_path, monkeypatch, capsys):
    path = tmp_path / "jq.json"
    path.write_text(json.dumps({"pages": {"jq": page("jq", "[options] <jq filter> [file...]")}}))
    expression = '.["then now"]'
    request = f"Use jq with filter '{expression}' on config.json."

    def model(prompt, system, schema, port, *, cache_prompt):
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["args"]["items"] == {"enum": [expression, "config.json"]}
        assert form["properties"]["args"]["minItems"] == 2
        return {
            "steps": [{"path": "jq", "options": {}, "args": ["config.json", expression]}],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["--catalog", str(path), "::", "--tool", "jq", request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"jq '{expression}' config.json"

    def repeated_file(*args, **kwargs):
        result = model(*args, **kwargs)
        result["steps"][0]["args"].append("config.json")
        return result

    monkeypatch.setattr("helpcat.model_client.request_plan", repeated_file)
    assert preview_request(["--catalog", str(path), "::", "--tool", "jq", request]) == 2
    assert "model repeated an input" in capsys.readouterr().err
    assert (
        preview_request(["--catalog", str(path), "::", "--tool", "jq", request + ", then sort it"])
        == 2
    )
    assert "every requested step" in capsys.readouterr().err


def test_ordered_request_scopes_paths_and_literals_to_each_indexed_tool(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cache = tmp_path / "commander"
    cache.mkdir()
    for tool, usage in [("wc", "[OPTION]... [FILE]..."), ("base64", "[OPTION]... [FILE]")]:
        (cache / f"{tool}.json").write_text(json.dumps({"pages": {tool: page(tool, usage)}}))
    request = "Use wc on counts.txt, then encode payload.bin with base64."
    result = {
        "steps": {
            "step_1": {"path": "wc", "options": {}, "args": ["counts.txt"]},
            "step_2": {"path": "base64", "options": {}, "args": ["payload.bin"]},
        },
        "question": "",
    }

    def model(prompt, system, schema, port, *, cache_prompt):
        assert prompt == request
        for key, step in result["steps"].items():
            [choice] = schema["properties"]["steps"]["properties"][key]["oneOf"]
            assert choice["properties"]["path"] == {"const": step["path"]}
            assert choice["properties"]["args"]["items"] == {"enum": step["args"]}
            assert choice["properties"]["args"]["minItems"] == 1
        return result

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request([request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "wc counts.txt && base64 payload.bin"

    result["steps"]["step_2"]["args"] = ["counts.txt"]
    monkeypatch.setattr("helpcat.model_client.request_plan", lambda *args, **kwargs: result)
    assert preview_request([request]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "absent from the request" in captured.err

    result["steps"]["step_2"]["args"] = []
    assert preview_request([request]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "omitted the requested input" in captured.err

    del result["steps"]["step_2"]
    assert preview_request([request]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "omitted an instruction" in captured.err


def test_pipeline_uses_documented_standard_input_without_file_argument(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cache = tmp_path / "commander"
    cache.mkdir()
    for name, detail in [
        ("base64", "Encode a file."),
        ("wc", "With no FILE, or when FILE is -, read standard input."),
    ]:
        usage = "[OPTION]... [FILE]..."
        if name == "wc":
            usage += "\n  or: wc [OPTION]... --files0-from=F"
        (cache / f"{name}.json").write_text(
            json.dumps({"pages": {name: page(name, usage, detail)}})
        )
    request = "Encode payload.bin with base64, then pipe its output into wc."
    plan = {
        "steps": {
            "step_1": {"path": "base64", "args": ["payload.bin"], "options": {}},
            "step_2": {"path": "wc", "args": [], "options": {}},
        },
        "question": "",
    }

    def model(prompt, system, schema, port, *, cache_prompt):
        assert prompt == request
        [choice] = schema["properties"]["steps"]["properties"]["step_2"]["oneOf"]
        assert choice["properties"]["args"]["maxItems"] == 0
        return plan

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request([request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "base64 payload.bin | wc"

    plan["steps"]["step_2"]["args"] = ["other.txt"]
    assert preview_request([request]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "standard input" in captured.err

    assert preview_request([request.rstrip(".") + " with --files0-from=other.txt"]) == 2
    assert "standard input" in capsys.readouterr().err

    (cache / "wc.json").write_text(
        json.dumps({"pages": {"wc": page("wc", "[OPTION]... [FILE]...", "Count words.")}})
    )
    assert preview_request([request]) == 2
    assert "standard input" in capsys.readouterr().err


def test_pull_and_run_binds_same_image_without_the_model(tmp_path, monkeypatch, capsys):
    catalog = tmp_path / "docker.json"
    pages = {
        "docker pull": page("docker pull", "[OPTIONS] NAME[:TAG|@DIGEST]", "Download an image"),
        "docker run": page("docker run", "[OPTIONS] IMAGE [COMMAND] [ARG...]", "Run a container"),
    }
    catalog.write_text(json.dumps({"pages": pages}))
    request = "docker pull hello-world image from Docker Hub then run it"

    def model(*args, **kwargs):
        pytest.fail("the two steps already have an explicit image")

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["--catalog", str(catalog), "::", "--tool", "docker", request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == (
        "docker pull hello-world && docker run hello-world"
    )


def test_documented_required_option_group_accepts_one_alias(tmp_path, monkeypatch, capsys):
    cut = parse_help(
        "Usage: cut OPTION... [FILE]...\n\nOptions:\n"
        "  -b, --bytes=LIST   select byte positions\n"
        "  -f, --fields=LIST  select fields\n"
        "  -d, --delimiter=DELIM  use DELIM as the field delimiter\n"
        "  -O, --output-delimiter=STRING  use STRING as the output delimiter\n"
        "\nUse one, and only one of -b or -f.\n",
        command_path=["cut"],
        engine=load_engine(),
    )
    pages = {"cut": {"catalog": cut}}
    form = form_from_page(pages["cut"])
    step = {"path": "cut", "args": ["data.csv"], "options": {"--fields": "2"}}
    assert compile_invocations({"steps": [step]}, pages, {"cut": form})[0] == [
        ["cut", "--fields=2", "data.csv"]
    ]
    invalid_options = (
        ({}, "exactly one"),
        ({"--fields": "2", "--bytes": "3"}, "exactly one"),
        ({"-f": "2", "--fields": "3"}, "conflicting values for aliases"),
    )
    for options, reason in invalid_options:
        step["options"] = options
        with pytest.raises(ValueError, match=reason):
            compile_invocations({"steps": [step]}, pages, {"cut": form})

    catalog = tmp_path / "cut.json"
    catalog.write_text(json.dumps({"pages": pages}))

    def model(prompt, system, schema, port, *, cache_prompt):
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["args"]["items"] == {"enum": ["data.csv"]}
        [options] = form["properties"]["options"]["oneOf"]
        assert options["required"] == ["--delimiter", "--fields"]
        assert set(options["properties"]) == {"--delimiter", "--fields"}
        assert options["properties"]["--delimiter"] == {"const": ","}
        assert options["properties"]["--fields"] == {"const": "2"}
        return {
            "steps": [
                {
                    "path": "cut",
                    "args": ["data.csv"],
                    "options": {"--fields": "2", "--delimiter": ","},
                }
            ],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    request = "Use cut to select field 2 with delimiter ',' from data.csv."
    assert preview_request(["--catalog", str(catalog), "::", "--tool", "cut", request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "cut --fields=2 --delimiter=, data.csv"


def test_stdin_evidence_keeps_required_operands_and_excludes_directory_modes():
    catalog = parse_help(
        "Usage: grep [OPTION]... PATTERNS [FILE]...\n\nOptions:\n"
        "  -r, --recursive           like --directories=recurse\n"
        "  -R, --dereference-recursive  likewise, but follow all symlinks\n"
        "  -i, --ignore-case         ignore case distinctions\n"
        "  -o, --only-matching       show only nonempty parts of matching lines\n"
        "\nIf no FILE is given, read standard\n"
        "input, but with -r, recursively search the working directory instead.\n",
        command_path=["grep"],
        engine=load_engine(),
    )
    entry = {"catalog": catalog}
    sink = stdin_form(form_from_page(entry), entry)
    assert (sink.minimum, sink.maximum) == (1, 1)
    assert set(sink.options) == {"-i", "--ignore-case", "-o", "--only-matching"}
    context = model_catalog("grep to show matching lines", {"grep": sink})
    assert not context["grep"]["options"]


def test_tool_is_inferred_from_indexed_help_and_sed_script_is_a_positional(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cache = tmp_path / "commander"
    cache.mkdir()
    head = page("head", "[OPTION]... [FILE]...", "Print the first 10 lines of each FILE")
    head["catalog"]["source"]["canonical_text"] = (
        "Usage: head [OPTION]... [FILE]...\n\nOptions:\n"
        "  -n, --lines=NUM  output the first NUM lines\n"
    )
    head["catalog"]["flags"] = [
        {
            "aliases": [
                {"value": "-n", "evidence": [{"line": 4}]},
                {"value": "--lines", "evidence": [{"line": 4}]},
            ],
            "arity": {"value": "required"},
            "description": {"literal": "output the first NUM lines", "evidence": [{"line": 4}]},
        }
    ]
    sed = page("sed", "[OPTION]... {script-only-if-no-other-script} [input-file]...", "")
    sed["catalog"]["source"]["canonical_text"] = (
        "Usage: sed [OPTION]... {script-only-if-no-other-script} [input-file]...\n"
        "\nOptions:\n  -e script, --expression=script\n"
        "                 add the script to the commands to be executed\n"
    )
    for name, entry in [("head", head), ("sed", sed)]:
        (cache / f"{name}.json").write_text(json.dumps({"pages": {name: entry}}))

    def model(prompt, system, schema, port, *, cache_prompt):
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["path"] == {"const": "head"}
        assert form["properties"]["options"]["required"] == ["--lines"]
        assert form["properties"]["options"]["properties"]["--lines"] == {"const": "5"}
        return {
            "steps": [{"path": "head", "options": {"--lines": "5"}, "args": ["data.txt"]}],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", model)
    assert preview_request(["Show the first 5 lines of data.txt"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "head --lines=5 data.txt"

    sed_request = "Replace every occurrence of old with new in data.txt using sed."

    def sed_model(prompt, system, schema, port, *, cache_prompt):
        [form] = schema["properties"]["steps"]["items"]["oneOf"]
        assert form["properties"]["path"] == {"const": "sed"}
        return {
            "steps": [
                {
                    "path": "sed",
                    "options": {},
                    "args": ["s/old/new/g", "data.txt"],
                }
            ],
            "question": "",
        }

    monkeypatch.setattr("helpcat.model_client.request_plan", sed_model)
    assert preview_request([sed_request]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "sed s/old/new/g data.txt"
