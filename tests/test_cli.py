import json
import subprocess
import sys

MAX_INPUT_BYTES = 1024 * 1024
MAX_CATALOG_JSON_BYTES = 64 * 1024 * 1024


def run(*args, text=""):
    return subprocess.run(
        [sys.executable, "-m", "helpcat", *args], input=text, text=True, capture_output=True
    )


def test_parse_query_and_errors(tmp_path):
    result = run("parse", "-", "--command", "demo", text="Options:\n  -v, --verbose  Details\n")
    assert result.returncode == 0, result.stderr
    cat = json.loads(result.stdout)
    path = tmp_path / "catalog.json"
    path.write_text(result.stdout)
    found = run("query", str(path), "--flag=-v")
    assert json.loads(found.stdout)["status"] == "found"
    assert json.loads(run("query", str(path), "--flag=-z").stdout)["status"] == "not_found"
    assert cat["flags"][0]["aliases"][0]["value"] == "-v"
    assert run("parse", "/no/such/file", "--command", "x").returncode == 2
    failed = run("parse", "-", "--command", "x", text="hello world")
    assert failed.returncode == 1
    assert json.loads(failed.stdout)["status"] == "failed"


def test_invalid_encoding_has_json_failure(tmp_path):
    path = tmp_path / "bad.txt"
    path.write_bytes(b"\xff")
    result = run("parse", str(path), "--command", "demo")
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "failed"


def test_oversized_file_is_rejected_without_a_partial_hash(tmp_path):
    path = tmp_path / "large.txt"
    path.write_bytes(b"x" * (MAX_INPUT_BYTES + 1))

    result = run("parse", str(path), "--command", "demo")

    assert result.returncode == 2
    assert "exceeds 1 MiB" in result.stderr
    assert "raw_sha256 unavailable" in result.stderr
    assert "raw_sha256" not in result.stdout


def test_oversized_stdin_is_rejected_without_a_partial_hash():
    result = run("parse", "-", "--command", "demo", text="x" * (MAX_INPUT_BYTES + 1))

    assert result.returncode == 2
    assert "exceeds 1 MiB" in result.stderr
    assert "raw_sha256 unavailable" in result.stderr
    assert "raw_sha256" not in result.stdout


def test_oversized_catalog_is_rejected_before_json_parsing(tmp_path):
    path = tmp_path / "large-catalog.json"
    with path.open("wb") as stream:
        stream.truncate(MAX_CATALOG_JSON_BYTES + 1)

    result = run("query", str(path), "--flag=--verbose")

    assert result.returncode == 2
    assert "catalog JSON exceeds" in result.stderr


def test_query_rejects_tampered_catalog(tmp_path):
    parsed = run("parse", "-", "--command", "demo", text="Options:\n  --verbose  Show progress.")
    catalog = json.loads(parsed.stdout)
    catalog["flags"][0]["aliases"][0]["value"] = "--delete"
    path = tmp_path / "tampered.json"
    path.write_text(json.dumps(catalog))

    result = run("query", str(path), "--flag=--delete")

    assert result.returncode == 2
    assert "transformation" in result.stderr


def test_rules_engine_does_not_load_optional_ml_dependencies():
    code = (
        "from helpcat import ParserEngine, parse_help; import sys; "
        'parse_help("Options:\\n  -v  Details", command_path=("x",),engine=ParserEngine()); '
        'assert "torch" not in sys.modules; assert "pycrfsuite" not in sys.modules'
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
