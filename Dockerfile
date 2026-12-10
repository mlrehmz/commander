FROM ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 AS uv
FROM python:3.13-alpine@sha256:758d04216452bb905dc25d2c34792b88c111eb4306b754a4cabb655293fca8a5 AS build

COPY --from=uv /uv /bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/commander UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src/helpcat ./src/helpcat
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-alpine@sha256:758d04216452bb905dc25d2c34792b88c111eb4306b754a4cabb655293fca8a5
LABEL org.opencontainers.image.title="Commander preview" \
      org.opencontainers.image.description="Preview sample commands with help evidence and parse supplied help text." \
      org.opencontainers.image.source="https://github.com/mlrehmz/commander" \
      org.opencontainers.image.version="0.1.1"
RUN python -m pip uninstall --yes pip \
    && rm -r /usr/local/lib/python3.13/ensurepip
COPY --from=build /opt/commander /opt/commander
USER 65532:65532
ENTRYPOINT ["/opt/commander/bin/python", "-I", "-B", "-m", "helpcat.container_cli"]
CMD ["preview"]
