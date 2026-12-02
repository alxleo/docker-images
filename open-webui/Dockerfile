# syntax=docker/dockerfile:1.28
FROM ghcr.io/open-webui/open-webui:v0.13.4@sha256:d5168bfbc28609eff5bea1b438dd864cf64d185cf6582c02244865e18385b901

LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

# Retire when Open WebUI supports read access to a connection's discovered base models.
RUN --mount=type=bind,source=shared-model-catalog.patch,target=/tmp/shared-model-catalog.patch \
    git -C /app apply --check /tmp/shared-model-catalog.patch \
    && git -C /app apply /tmp/shared-model-catalog.patch \
    && groupadd --gid 1000 open-webui \
    && useradd --uid 1000 --gid open-webui --home-dir /app/backend/data --no-create-home --shell /usr/sbin/nologin open-webui \
    && chown open-webui:open-webui /app/backend/data /app/backend/data/cache \
    && chown -R open-webui:open-webui /app/backend/open_webui/static

ENV HOME=/app/backend/data
# This value is only the path where upstream start.sh reads the generated key.
# hadolint ignore=DL3064
ENV WEBUI_SECRET_KEY_FILE=/app/backend/data/.webui_secret_key

USER 1000:1000
