import json
import subprocess

import pytest

from helpcat.commander import main
from helpcat.docker_lifecycle import execute_lifecycle, lifecycle_plan, remove_namespace_plan

REQUEST = (
    "Pull the official docker.io/library/hello-world:latest image from Docker Hub. "
    "Run it once so I can see the hello message. Remove the temporary container after it exits, "
    "then remove the image only if this run pulled it for the first time."
)
ID = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64


def page(path, usage, options=""):
    source = f"Usage: {path} {usage}\n\nOptions:\n{options}"
    return {
        "catalog": {"command_path": path.split(), "source": {"canonical_text": source}, "flags": []}
    }


@pytest.fixture
def pages():
    return {
        "docker image ls": page(
            "docker image ls",
            "[OPTIONS] [REPOSITORY[:TAG]]",
            "      --quiet    Show IDs\n      --no-trunc    Do not truncate output\n"
            "      --format string    Format output\n",
        ),
        "docker pull": page("docker pull", "[OPTIONS] NAME[:TAG|@DIGEST]"),
        "docker run": page(
            "docker run",
            "[OPTIONS] IMAGE [COMMAND] [ARG...]",
            "      --rm    Remove the container after it exits\n"
            "      --pull string    Pull policy\n",
        ),
        "docker image rm": page(
            "docker image rm",
            "[OPTIONS] IMAGE [IMAGE...]",
            "      --no-prune    Keep untagged parents\n",
        ),
    }


def test_preview_and_decline_never_touch_docker(pages, tmp_path, monkeypatch, capsys):
    snapshot = tmp_path / "docker.json"
    snapshot.write_text(json.dumps({"pages": pages}))
    assert main(["--catalog", str(snapshot), "::", "--preview", REQUEST]) == 0
    preview = capsys.readouterr().out
    assert "docker run --rm --pull never" in preview
    assert "Only if this run pulled it and the tag is unchanged" in preview

    def fail(*args, **kwargs):
        pytest.fail("Docker must not run without confirmation")

    monkeypatch.setattr("helpcat.docker_lifecycle.subprocess.run", fail)
    monkeypatch.setattr("helpcat.commander.sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("helpcat.commander.sys.stdout.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert main(["--catalog", str(snapshot), "run", REQUEST]) == 0
    assert "Cancelled" in capsys.readouterr().err


def test_remove_namespace_preview_matches_only_exact_local_tag_prefix(pages, monkeypatch):
    def listing(argv, **kwargs):
        assert argv == ["docker", "image", "ls", "--format", "json"]
        rows = [
            {"Repository": "example/app", "Tag": "dev"},
            {"Repository": "example/app", "Tag": "stable"},
            {"Repository": "example-other/app", "Tag": "dev"},
            {"Repository": "example/app", "Tag": "<none>"},
        ]
        return subprocess.CompletedProcess(argv, 0, "\n".join(map(json.dumps, rows)), "")

    monkeypatch.setattr("helpcat.docker_lifecycle.subprocess.run", listing)
    commands, _ = remove_namespace_plan("docker delete the images in example/", pages)
    assert commands == [["docker", "image", "rm", "example/app:dev", "example/app:stable"]]


@pytest.mark.parametrize(
    ("checks", "run_code", "expected_remove"),
    [
        (["", ID, ID], 0, True),
        ([ID], 0, False),
        (["", ID, OTHER], 0, False),
        (["", ID, ID], 7, True),
    ],
)
def test_cleanup_respects_ownership_and_preserves_run_status(
    pages, monkeypatch, checks, run_code, expected_remove
):
    plan = lifecycle_plan(REQUEST, pages)
    calls = []
    ids = iter(checks)

    def docker(argv, **kwargs):
        calls.append(argv)
        if argv == plan.inspect:
            return subprocess.CompletedProcess(argv, 0, next(ids) + "\n", "")
        code = run_code if argv[:2] == ["docker", "run"] else 0
        return subprocess.CompletedProcess(argv, code)

    monkeypatch.setattr("helpcat.docker_lifecycle.subprocess.run", docker)
    assert execute_lifecycle(plan, lambda _: None) == run_code
    assert (plan.remove in calls) == expected_remove
    assert (plan.pull in calls) == (checks[0] == "")
    assert [*plan.run[:-1], ID] in calls


def test_refuses_to_assume_an_unavailable_daemon_means_absent(pages, monkeypatch):
    plan = lifecycle_plan(REQUEST, pages)
    calls = []

    def docker(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "permission denied")

    monkeypatch.setattr("helpcat.docker_lifecycle.subprocess.run", docker)
    with pytest.raises(ValueError, match="could not check the local image"):
        execute_lifecycle(plan, lambda _: None)
    assert calls == [plan.inspect]
