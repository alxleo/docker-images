# syntax=docker/dockerfile:1.29
FROM docker.io/litellm/litellm:v1.115.0@sha256:985c86adab944dc7d8dc88ff8a1b8d325c221b196c965ab1747f29eb5a33fc07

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
