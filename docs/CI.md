# Continuous integration

The public pipeline is defined in [`.gitlab-ci.yml`](../.gitlab-ci.yml). It pins the
official uv/Python 3.13 image and checks the installed wheel, lint and formatting,
deterministic tests, then builds the container image and checks its runtime isolation.

The container job uses Docker-in-Docker with TLS. A GitLab runner that executes this job
must allow the Docker executor's privileged mode and mount `/certs/client` for the
service. Use an isolated runner for public contributions. The deterministic job does
not need a privileged runner.

GitLab CI starts pipelines when this repository is hosted or mirrored in a GitLab
project. The GitHub repository remains the canonical public source. Its GitHub Actions
workflow has been removed, so GitHub pushes do not launch Actions.

## Run checks locally

Use Python 3.13, Docker, and `uv`:

```sh
make check
docker build --tag commander:ci .
sh tests/check-container.sh commander:ci
```

To run the GitLab YAML locally without a GitLab server or registered runner, install
[`gitlab-ci-local`](https://github.com/firecow/gitlab-ci-local) and run:

```sh
mkdir -p .gitlab-ci-local/certs
gitlab-ci-local --file .gitlab-ci.yml --privileged \
  --volume "$PWD/.gitlab-ci-local/certs:/certs/client"
```

The local runner uses Docker to run job images and services. A real GitLab pipeline is
the final check for runner configuration, protected variables, and GitLab-specific
pipeline behavior.
