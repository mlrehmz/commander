"""File-only command line interface."""

import argparse
import hashlib
from contextlib import nullcontext

from jsonschema import ValidationError
import json
import sys
from pathlib import Path

from . import parse_help, validate_catalog
from .core import MAX_INPUT_BYTES
from .engines import load_engine

MAX_CATALOG_JSON_BYTES = 64 * 1024 * 1024


def _read_bounded(stream, limit, label):
    raw = bytearray()
    while len(raw) <= limit:
        chunk = stream.read(min(65536, limit + 1 - len(raw)))
        if not chunk:
            break
        raw.extend(chunk)
    if len(raw) > limit:
        message = f"{label} exceeds {limit // (1024 * 1024)} MiB limit"
        if label == "input":
            message += "; raw_sha256 unavailable for rejected input"
        raise ValueError(message)
    return bytes(raw)


def _read_file_bounded(path, limit, label):
    path = Path(path)
    if path.stat().st_size > limit:
        raise ValueError(f"{label} exceeds {limit // (1024 * 1024)} MiB limit")
    with path.open("rb") as stream:
        return _read_bounded(stream, limit, label)


def query(catalog, spelling):
    """Return one flag record from a valid catalog, or raise ValueError."""
    validate_catalog(catalog)
    records = [f for f in catalog["flags"] if spelling in [a["value"] for a in f["aliases"]]]
    return {
        "status": "not_found" if not records else "found" if len(records) == 1 else "ambiguous",
        "records": records,
    }


def main(argv=None):
    """Parse supplied help or query a saved catalog; return an exit code."""
    parser = argparse.ArgumentParser(prog="helpcat")
    sub = parser.add_subparsers(dest="operation", required=True)
    parse = sub.add_parser("parse")
    parse.add_argument("input")
    parse.add_argument("--command", action="append", required=True)
    parse.add_argument("--engine", choices=["rules", "crf", "neural"], default="rules")
    parse.add_argument("--model")
    parse.add_argument("--policy")
    parse.add_argument("--cache-dir", help="reuse versioned neural input features")
    q = sub.add_parser("query")
    q.add_argument("catalog")
    q.add_argument("--flag", required=True)
    args = parser.parse_args(argv)
    try:
        if args.operation == "parse":
            if args.input == "-":
                stream_context = nullcontext(sys.stdin.buffer)
            else:
                input_path = Path(args.input)
                if input_path.stat().st_size > MAX_INPUT_BYTES:
                    raise ValueError(
                        "input exceeds 1 MiB; raw_sha256 unavailable for rejected input"
                    )
                stream_context = input_path.open("rb")
            with stream_context as stream:
                raw = _read_bounded(stream, MAX_INPUT_BYTES, "input")
            digest = hashlib.sha256(raw).hexdigest()
            engine = load_engine(
                args.engine, model=args.model, policy=args.policy, cache=args.cache_dir
            )
            try:
                text = raw.decode("utf-8")
            except UnicodeError:
                result = parse_help("", command_path=tuple(args.command), engine=engine)
                result["source"]["raw_sha256"] = hashlib.sha256(raw).hexdigest()
                result["diagnostics"] = ["invalid UTF-8 input"]
            else:
                result = parse_help(text, command_path=tuple(args.command), engine=engine)
            result["source"]["raw_sha256"] = digest
            code = 1 if result["status"] == "failed" else 0
            for diagnostic in result["diagnostics"]:
                print(f"helpcat: {diagnostic}", file=sys.stderr)
        else:
            raw = _read_file_bounded(args.catalog, MAX_CATALOG_JSON_BYTES, "catalog JSON")
            result = query(json.loads(raw.decode("utf-8")), args.flag)
            code = 0
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (OSError, ValueError, ImportError) as exc:
        print(f"helpcat: {exc}", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"helpcat: invalid catalog: {exc.message}", file=sys.stderr)
        return 2
