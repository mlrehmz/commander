"""Measure warm parsing and cold CLI latency on development data."""

import argparse
import hashlib
import json
import math
import os
import platform
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from evaluate_dev import sha256

from helpcat import parse_help
from helpcat.corpus import load_manifest
from helpcat.engines import load_engine

THREADS = 2
WARMUPS = 10
TIMED_CALLS = 100


def warm_p95(engine, pages):
    timings = []
    for call in range(WARMUPS + TIMED_CALLS):
        _, command_path, raw = pages[call % len(pages)]
        started = time.perf_counter()
        parse_help(raw.decode("utf-8"), command_path=command_path, engine=engine)
        if call >= WARMUPS:
            timings.append((time.perf_counter() - started) * 1000)
    return sorted(timings)[math.ceil(0.95 * len(timings)) - 1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--threshold", type=float, required=True)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("the resource benchmark measures Linux peak RSS")
    cpu = next(
        (
            line.partition(":")[2].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        ),
        platform.machine(),
    )

    os.environ.update(OMP_NUM_THREADS=str(THREADS), MKL_NUM_THREADS=str(THREADS))
    import torch

    torch.set_num_threads(THREADS)
    torch.set_num_interop_threads(THREADS)
    manifest_bytes = args.manifest.read_bytes()
    _, records = load_manifest(args.manifest, splits=("dev",), manifest_bytes=manifest_bytes)
    groups = {"up_to_200_lines": [], "over_200_lines": []}
    for entry, source, _ in records:
        lines = len(source["canonical_text"].split("\n"))
        raw = (args.manifest.parent / entry["input"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["raw_sha256"]:
            raise ValueError(f"capture changed during benchmark setup: {entry['id']}")
        group = "up_to_200_lines" if lines <= 200 else "over_200_lines"
        groups[group].append((entry["id"], tuple(entry["command_path"]), raw))
    if not groups["up_to_200_lines"]:
        raise ValueError("the development split needs at least one page of up to 200 lines")

    with tempfile.TemporaryDirectory() as directory:
        policy = Path(directory) / "policy.json"
        policy.write_text(json.dumps({"engine": "neural", "threshold": args.threshold}))
        engine = load_engine("neural", model=args.model, policy=policy)
        warm = {
            name: {"pages": [page[0] for page in pages], "p95_ms": warm_p95(engine, pages)}
            for name, pages in groups.items()
            if pages
        }
        peak_rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        capture_id, command_path, raw = groups["up_to_200_lines"][0]
        cli = [
            sys.executable,
            "-m",
            "helpcat",
            "parse",
            "-",
            "--engine",
            "neural",
            "--model",
            str(args.model),
            "--policy",
            str(policy),
        ]
        for part in command_path:
            cli.extend(["--command", part])
        started = time.perf_counter()
        subprocess.run(cli, input=raw, stdout=subprocess.DEVNULL, check=True)
        cold_ms = (time.perf_counter() - started) * 1000

    print(
        json.dumps(
            {
                "split": "dev",
                "platform": platform.platform(),
                "cpu": cpu,
                "python": platform.python_version(),
                "revision": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], text=True
                ).strip(),
                "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "model_sha256": sha256(args.model),
                "threshold": args.threshold,
                "threads": THREADS,
                "warmups_per_group": WARMUPS,
                "timed_calls_per_group": TIMED_CALLS,
                "warm": warm,
                "peak_rss_mib": peak_rss_mib,
                "artifact_bytes": args.model.stat().st_size,
                "cold_cli": {"page": capture_id, "elapsed_ms": cold_ms},
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
