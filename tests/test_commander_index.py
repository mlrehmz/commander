import json
import shutil
from subprocess import CompletedProcess

import pytest

from helpcat import parse_help
from helpcat.command_index import (
    capture_help,
    git_advertised_paths,
    index_explicit_help,
    index_tool,
)
from helpcat.commander import main, render
from helpcat.engines import load_engine


def test_docker_indexes_nested_help_without_following_plugins(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    calls = []
    transcript = {
        ("--version",): "Docker version test\n",
        ("help",): "Usage: docker COMMAND\n\nManagement Commands:\n"
        "  container   Manage containers\n  compose*    Docker Compose\n",
        ("help", "container"): "Usage: docker container COMMAND\n\nCommands:\n"
        "  ls          List containers\n",
        ("help", "container", "ls"): "Usage: docker container ls [OPTIONS]\n\nOptions:\n"
        "  -a, --all   Show all containers\n",
    }

    def capture(tool, executable, args, cwd):
        calls.append(tuple(args))
        return transcript[tuple(args)]

    monkeypatch.setattr("helpcat.command_index.capture_help", capture)
    path = tmp_path / "docker.json"
    index_tool("docker", "docker", load_engine(), path, jobs=2)
    pages = json.loads(path.read_text())["pages"]
    assert set(pages) == {"docker", "docker container", "docker container ls"}
    assert sorted(calls) == sorted(transcript)
    assert "100%" in capsys.readouterr().err
    assert (
        main(["--catalog", str(path), "explain", "docker", "container", "ls", "--flag=--all"]) == 0
    )
    assert "Show all containers" in capsys.readouterr().out
    assert main(["--catalog", str(path), "inspect", "docker", "container", "ls"]) == 0
    assert "docker container ls --all — “Show all containers”" in capsys.readouterr().out
    assert (
        main(["--catalog", str(path), "::", "--preview", "--tool", "docker", "List all containers"])
        == 0
    )
    assert capsys.readouterr().out.splitlines()[0] == "docker container ls --all"
    assert main(["--catalog", str(path), "::", "--preview", "List all containers"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "docker container ls --all"

    calls.clear()
    monkeypatch.setattr("helpcat.commander.sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("helpcat.commander.sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert main(["--catalog", str(path), "List all containers"]) == 0
    assert "Cancelled" in capsys.readouterr().err
    assert not calls

    def confirmed(argv, check):
        calls.append(tuple(argv))
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr("builtins.input", lambda _: "yes")
    monkeypatch.setattr("helpcat.commander.subprocess.run", confirmed)
    assert main(["--catalog", str(path), "List all containers"]) == 0
    assert calls == [("docker", "container", "ls", "--all")]


def test_git_indexes_nested_usage_paths(tmp_path, monkeypatch):
    transcript = {
        ("--version",): "git version test\n",
        ("--list-cmds=builtins",): "remote",
        ("-h",): "usage: git <command> [<args>]\n",
        ("remote", "-h"): "usage: git remote [<options>]\n   or: git remote add <name> <url>\n",
        ("remote", "add", "-h"): "usage: git remote add <name> <url>\n",
    }

    def capture(tool, executable, args, cwd):
        return transcript[tuple(args)]

    monkeypatch.setattr("helpcat.command_index.capture_help", capture)
    path = tmp_path / "git.json"
    index_tool("git", "git", load_engine(), path, jobs=2)
    pages = json.loads(path.read_text())["pages"]
    assert set(pages) == {"git", "git remote", "git remote add"}


def test_git_usage_parser_ignores_following_section_headings():
    diff_help = (
        "usage: git diff-files [-q] [<common-diff-options>] [<path>...]\n\ncommon diff options:\n"
    )
    rev_list_help = "usage: git rev-list [<options>] <commit>...\n\n  limiting output:\n"

    assert git_advertised_paths(diff_help, ("git", "diff-files")) == {}
    assert git_advertised_paths(rev_list_help, ("git", "rev-list")) == {}
    assert git_advertised_paths(diff_help, ("git", "diff")) == {}


def test_git_nested_help_runs_in_an_isolated_repository(tmp_path):
    executable = shutil.which("git")
    assert executable is not None
    path = tmp_path / "git.json"
    index_explicit_help(("git", "remote", "add"), executable, load_engine(), path)
    pages = json.loads(path.read_text())["pages"]
    assert set(pages) == {"git remote add"}


def test_capture_help_replaces_invalid_utf8_in_tool_output(tmp_path, monkeypatch):
    def run(argv, **kwargs):
        return CompletedProcess(
            argv, 0, stdout=b"Usage: uv --help\nDescription: \xff\n", stderr=b""
        )

    monkeypatch.setattr("helpcat.command_index.subprocess.run", run)

    source = capture_help("uv", "/bin/uv", ["--help"], tmp_path)

    assert source == "Usage: uv --help\nDescription: \ufffd\n"


def test_model_cannot_replace_explicit_path_or_quoted_message():
    request = 'Stage "Notes v2.md", then commit with message "Update docs".'
    supported = {"add": {}, "commit": {"-m": ("Commit message", 5)}}
    add = {"command": "add", "options": {}, "paths": ["Notes v2.md"]}
    commit = {"command": "commit", "options": {"-m": "Update docs"}, "paths": []}
    plan = {"steps": [add, commit]}

    assert render(plan, supported, request=request)[0] == [
        ["git", "add", "--", "Notes v2.md"],
        ["git", "commit", "-m", "Update docs"],
    ]
    add["paths"] = ["a.txt"]
    with pytest.raises(ValueError, match="path absent"):
        render(plan, supported, request=request)
    add["paths"] = ["Notes v2.md"]
    commit["options"]["-m"] = "Update documentation"
    with pytest.raises(ValueError, match="commit message"):
        render(plan, supported, request=request)


def test_commit_message_may_begin_with_a_dash():
    request = 'Commit with message "- WIP".'
    plan = {"steps": [{"command": "commit", "options": {"-m": "- WIP"}, "paths": []}]}
    supported = {"commit": {"-m": ("Use the given message", 8)}}

    commands, _ = render(plan, supported, request=request)

    assert commands == [["git", "commit", "-m", "- WIP"]]


@pytest.mark.parametrize("request_text", ["Stage notes.txt.", "Stage all except notes.txt."])
def test_git_stage_all_requires_explicit_scope(request_text):
    supported = {"add": {"-A": ("add all changes", 1)}}
    plan = {"steps": [{"command": "add", "options": {"-A": None}, "paths": []}]}
    with pytest.raises(ValueError, match="explicitly request staging all changes"):
        render(plan, supported, request=request_text)
    assert render(plan, supported, request="Stage all changes.")[0] == [["git", "add", "-A"]]


def test_index_installed_tool_by_path_without_replacing_other_pages(tmp_path, monkeypatch):
    monkeypatch.setattr("helpcat.commander.shutil.which", lambda tool: f"/bin/{tool}")
    calls = []

    def run(argv, *, executable, cwd, env, capture_output, timeout, check):
        calls.append((executable, argv))
        assert env["HOME"] == cwd
        path = argv[0] if "invalid" in argv else " ".join(argv[:-1])
        source = f"Usage: {path} [OPTIONS]\n\nShow the directory\n"
        return CompletedProcess(argv, 0, stdout=source.encode(), stderr=b"")

    monkeypatch.setattr("helpcat.command_index.subprocess.run", run)
    path = tmp_path / "uv.json"
    cli = ["--catalog", str(path), "index", "uv"]
    assert main([*cli]) == 0
    assert main([*cli, "cache", "dir"]) == 0
    assert set(json.loads(path.read_text())["pages"]) == {"uv", "uv cache dir"}
    assert json.loads(path.read_text())["indexed_at"].endswith("+00:00")
    previous = path.read_bytes()
    assert main([*cli, "invalid"]) == 2
    assert path.read_bytes() == previous
    assert calls == [
        ("/bin/uv", ["uv", "--help"]),
        ("/bin/uv", ["uv", "cache", "dir", "--help"]),
        ("/bin/uv", ["uv", "invalid", "--help"]),
    ]


def test_import_rejects_a_child_synopsis_for_the_parent_path(tmp_path, capsys):
    help_file = tmp_path / "help.txt"
    target = tmp_path / "uv.json"
    help_file.write_text("Usage: uv cache dir [OPTIONS]\n\nShow the cache directory.\n")
    assert (
        main(["--catalog", str(target), "index", "uv", "cache", "--help-file", str(help_file)]) == 2
    )
    assert "does not document the specified path" in capsys.readouterr().err
    assert not target.exists()


def test_git_conditional_status_is_rejected_before_planning(tmp_path, monkeypatch, capsys):
    target = tmp_path / "git.json"
    catalog = parse_help(
        "usage: git status [<options>]\n", command_path=("git", "status"), engine=load_engine()
    )
    target.write_text(json.dumps({"pages": {"git status": {"catalog": catalog}}}))

    def unexpected_plan(*args, **kwargs):
        pytest.fail("a conditional Git request reached the model")

    monkeypatch.setattr("helpcat.commander.propose", unexpected_plan)
    assert (
        main(["--catalog", str(target), "::", "--preview", "Show Git status if it is clean"]) == 2
    )
    assert "conditional workflows" in capsys.readouterr().err


def test_list_saved_catalog_reports_pages_version_and_storage(tmp_path, capsys):
    path = tmp_path / "docker.json"
    pages = {
        "docker": {"catalog": {"status": "complete"}},
        "docker image ls": {"catalog": {"status": "partial"}},
    }
    path.write_text(
        json.dumps(
            {
                "version": "Docker version 29.10.1",
                "indexed_at": "2026-12-09T19:15:00+00:00",
                "pages": pages,
                "failures": {"docker build": "help unavailable"},
            }
        )
    )

    assert main(["--catalog", str(path), "list"]) == 0

    output = capsys.readouterr().out
    assert "docker  ·  Docker version 29.10.1" in output
    assert "2 help pages (1 partial, 1 skipped)" in output
    assert "indexed 2026-12-09T19:15:00+00:00" in output
    assert str(path) in output


def test_remove_catalog_requires_confirmation_and_deletes_only_selected_catalog(
    tmp_path, monkeypatch, capsys
):
    path = tmp_path / "docker.json"
    other = tmp_path / "docker-notes.json"
    path.write_text(json.dumps({"pages": {"docker": {}}}))
    other.write_text("keep me")
    monkeypatch.setattr("helpcat.commander.sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")

    assert main(["--catalog", str(path), "remove"]) == 0
    assert path.exists()
    assert "Cancelled" in capsys.readouterr().out

    assert main(["--catalog", str(path), "remove", "--yes"]) == 0
    assert not path.exists()
    assert other.read_text() == "keep me"
    assert "Removed 1 help pages" in capsys.readouterr().out


def test_list_default_cache_and_empty_state(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert main(["list"]) == 0
    assert "No indexed tools yet" in capsys.readouterr().out


def test_builtin_docker_request_beats_git_list_forms(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    cache = tmp_path / "commander"
    cache.mkdir()
    docker = parse_help(
        "Usage: docker container ls [OPTIONS]\n\nOptions:\n  -a, --all  Show all containers\n",
        command_path=["docker", "container", "ls"],
        engine=load_engine(),
    )
    git = parse_help(
        "Usage: git stash list [<log-options>] [<stash>]\n\nList stash entries.\n",
        command_path=["git", "stash", "list"],
        engine=load_engine(),
    )
    (cache / "docker.json").write_text(
        json.dumps({"pages": {"docker container ls": {"catalog": docker}}})
    )
    (cache / "git.json").write_text(json.dumps({"pages": {"git stash list": {"catalog": git}}}))

    def no_model(*args, **kwargs):
        pytest.fail("the exact Docker suggestion should not call the model")

    monkeypatch.setattr("helpcat.model_client.request_plan", no_model)
    assert main(["::", "--preview", "List all containers"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "docker container ls --all"
