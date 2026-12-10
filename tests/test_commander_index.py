import json
from subprocess import CompletedProcess

import pytest

from helpcat.command_index import index_tool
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
    assert (
        main(["--catalog", str(path), "::", "--preview", "--tool", "docker", "List all containers"])
        == 0
    )
    assert capsys.readouterr().out.splitlines()[0] == "docker container ls --all"
    assert main(["--catalog", str(path), "::", "--preview", "List all containers"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "docker container ls --all"

    calls.clear()
    monkeypatch.setattr("helpcat.commander.sys.stdin.isatty", lambda: True)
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
    previous = path.read_bytes()
    assert main([*cli, "invalid"]) == 2
    assert path.read_bytes() == previous
    assert calls == [
        ("/bin/uv", ["uv", "--help"]),
        ("/bin/uv", ["uv", "cache", "dir", "--help"]),
        ("/bin/uv", ["uv", "invalid", "--help"]),
    ]
