#!/bin/sh
set -eu

image=${1:?Pass the Commander image tag}
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT

run() {
    docker run --rm --network=none --read-only --cap-drop=ALL \
        --security-opt=no-new-privileges --memory=128m --cpus=1 --pids-limit=32 "$@"
}

run_python() {
    docker run --rm -i --network=none --read-only --cap-drop=ALL \
        --security-opt=no-new-privileges --memory=128m --cpus=1 --pids-limit=32 \
        --entrypoint /opt/commander/bin/python "$image" -I -B -c "$1"
}

reject() {
    status=0
    run "$@" > "$scratch/rejected" 2>&1 || status=$?
    [ "$status" -eq 2 ] || { cat "$scratch/rejected" >&2; return 1; }
}

docker image inspect "$image" | run_python '
import json, sys
config = json.load(sys.stdin)[0]["Config"]
assert config["User"] == "65532:65532", config["User"]
assert not config.get("ExposedPorts") and not config.get("Volumes")
'
run "$image" > "$scratch/git-preview"
grep -Fx 'git status --short' "$scratch/git-preview"
grep -Fx 'Bundled help:' "$scratch/git-preview"
run "$image" preview 'List all containers' > "$scratch/docker-preview"
grep -Fx 'docker container ls --all' "$scratch/docker-preview"
run -i "$image" parse --command helpecho < examples/demo-help.txt > "$scratch/catalog"
run_python '
import json
import sys

catalog = json.load(sys.stdin)
assert catalog["status"] == "ok"
assert any(alias["value"] == "--output" for flag in catalog["flags"] for alias in flag["aliases"])
' < "$scratch/catalog"
reject "$image" run 'List all containers'
reject "$image" preview 'Commit every change'
reject "$image" parse --command demo /etc/passwd
run_python 'import sys; sys.stdout.buffer.write(b"a" * (1024 * 1024 + 1))' > "$scratch/oversize"
reject -i "$image" parse --command demo < "$scratch/oversize"
grep -F 'exceeds 1 MiB' "$scratch/rejected"
run --entrypoint /opt/commander/bin/python "$image" -B -c '
import os, socket
from pathlib import Path

status = Path("/proc/self/status").read_text().splitlines()
assert os.geteuid() == 65532
assert "CapEff:\t0000000000000000" in status
assert "NoNewPrivs:\t1" in status
assert "Seccomp:\t2" in status
assert [name for _, name in socket.if_nameindex()] == ["lo"]
assert os.statvfs("/").f_flag & os.ST_RDONLY
assert not Path("/var/run/docker.sock").exists()
print("Container runtime isolation checks passed")
'
