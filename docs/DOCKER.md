# Commander Docker preview

The container shows sample Git and Docker commands with bundled help. It also
parses help text from stdin into a JSON catalog. For live indexing, local models,
and interactive execution, use the [native CLI](COMMANDER.md).

## Download

The preview image is available for Linux x86-64 on
[Docker Hub](https://hub.docker.com/r/haaamzaaah/commander).

```sh
image=haaamzaaah/commander:0.1.1-preview
docker pull "$image"
```

For a digest-pinned pull, use
`haaamzaaah/commander@sha256:7d13c39ef31ef4609ce27461215cee708e1fcd2ef80236da3dd247baf8e33e2e`.

## Run an offline preview

```sh
docker run --rm --network=none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --memory=128m --cpus=1 --pids-limit=32 \
  "$image" preview "Show a short Git status"
```

Try `List running containers` or `List all containers` for a Docker example.
The preview uses sample help bundled with the image. It needs no mounts, host
credentials, network connection, or Docker socket.

## Parse a help file

Use stdin to supply the file without mounting its directory.

```sh
docker run --rm -i --network=none --read-only --cap-drop=ALL \
  --security-opt=no-new-privileges --memory=128m --cpus=1 --pids-limit=32 \
  "$image" parse --command demo < examples/demo-help.txt
```

The catalog includes the supplied text and its source spans. Keep the resulting
JSON private if the input contains private text.

## Build and verify from source

```sh
docker build --tag commander:preview .
sh tests/check-container.sh commander:preview
```

Set `image=commander:preview` to use your local build in the examples above.
The release uses pinned base images and locked Python dependencies. The smoke
test checks the runtime restrictions and confirms that the entry point rejects
execution requests and oversized input.
