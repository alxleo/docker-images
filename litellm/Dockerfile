# syntax=docker/dockerfile:1.29
FROM docker.io/litellm/litellm:v1.116.0@sha256:3da50b8ad7c69c7188b1da1bde3c42f0b60d87abdf4d931a374e916dfc041c31

LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"

# Keep configured pricing authoritative and share subscription snapshots.
# mcp-discovery-initialization: starts subscription relays concurrently and
# shares one catalog snapshot, so legacy tools/list does not wait on serial
# scans. Upstream: https://github.com/BerriAI/litellm/pull/50109. Remove at
# stable v1.117.0, and first rewrite test/test-litellm-mcp-discovery.py, which
# asserts this patch's exact catalog read counts.
# The stock image's non-root account owns the Python installation.
USER 0
RUN --mount=type=bind,target=/tmp/fixes \
    apk add --no-cache --virtual .litellm-patch patch \
    && patch --batch --fuzz=0 --directory=/app/.venv/lib/python3.13/site-packages --strip=1 < /tmp/fixes/budget-pricing-identity.patch \
    && patch --batch --fuzz=0 --directory=/app/.venv/lib/python3.13/site-packages --strip=1 < /tmp/fixes/mcp-discovery-initialization.patch \
    && apk del .litellm-patch
# user-has-group:exempt=65532 -- restore the upstream Wolfi nonroot UID and GID for Kubernetes.
USER 65532:65532
