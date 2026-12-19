# syntax=docker/dockerfile:1.29
FROM docker.io/litellm/litellm:v1.114.1@sha256:978a6546f3789c5632eed2416c3fd9e908632d7ce330ab9ba3d48fe1022029d6

LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"

# Keep configured pricing authoritative, charge MCP calls once and share subscription snapshots.
# The stock image's non-root account owns the Python installation.
USER 0
RUN --mount=type=bind,target=/tmp/fixes \
    apk add --no-cache --virtual .litellm-patch patch \
    && patch --batch --fuzz=0 --directory=/app/.venv/lib/python3.13/site-packages --strip=1 < /tmp/fixes/budget-pricing-identity.patch \
    && patch --batch --fuzz=0 --directory=/app/.venv/lib/python3.13/site-packages --strip=1 < /tmp/fixes/mcp-rest-admission.patch \
    && patch --batch --fuzz=0 --directory=/app/.venv/lib/python3.13/site-packages --strip=1 < /tmp/fixes/mcp-discovery-initialization.patch \
    && apk del .litellm-patch
# user-has-group:exempt=65532 -- restore the upstream Wolfi nonroot UID and GID for Kubernetes.
USER 65532:65532
