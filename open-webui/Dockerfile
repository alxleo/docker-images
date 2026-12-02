# syntax=docker/dockerfile:1.28
FROM ghcr.io/open-webui/open-webui:v0.13.4@sha256:d5168bfbc28609eff5bea1b438dd864cf64d185cf6582c02244865e18385b901

LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

# Retire when Open WebUI supports read access to a connection's discovered base models.
RUN --mount=type=bind,source=shared-model-catalog.patch,target=/tmp/shared-model-catalog.patch \
    git -C /app apply --check /tmp/shared-model-catalog.patch \
    && git -C /app apply /tmp/shared-model-catalog.patch

USER 1000:1000
