ARG OPEN_TERMINAL_IMAGE=ghcr.io/open-webui/open-terminal:0.19.4-openshift@sha256:0e8e68594b17022b8ad6a785ee8974496ce66bcdef83d851a656e5fc86b7f7ba
FROM ${OPEN_TERMINAL_IMAGE} AS release
ARG TARGETARCH
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) asset=opencode-linux-x64-baseline.tar.gz; digest=df2551f1e95cb7f2a2582643303693faf09d0cda16689d5f9f7b1ff380bdd170 ;; \
      arm64) asset=opencode-linux-arm64.tar.gz; digest=14416c34a8b777a9f4f1631eb17b6c4d075c0c7b9a715d45eb7782217437af19 ;; \
      *) printf 'Unsupported architecture: %s\n' "$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    curl --fail --silent --show-error --location --proto '=https' --max-time 120 \
      "https://github.com/anomalyco/opencode/releases/download/v2.6.4/$asset" -o /tmp/opencode.tar.gz; \
    printf '%s  %s\n' "$digest" /tmp/opencode.tar.gz > /tmp/opencode.sha256; \
    sha256sum --check /tmp/opencode.sha256; \
    tar -xzf /tmp/opencode.tar.gz -C /tmp opencode
RUN set -eu; \
    version=2.105.0; \
    case "$TARGETARCH" in \
      amd64) digest=79e7ab5db738c48777b696e374f8b428f0647debfb424f44d2f426370407fe2f ;; \
      arm64) digest=b1278c75107423d818f1937fd92cafc9e5e9b606631568f68d7fb816f5885a02 ;; \
      *) printf 'Unsupported architecture: %s\n' "$TARGETARCH" >&2; exit 1 ;; \
    esac; \
    archive="gh_${version}_linux_${TARGETARCH}"; \
    curl --fail --silent --show-error --location --proto '=https' --max-time 120 \
      "https://github.com/cli/cli/releases/download/v${version}/${archive}.tar.gz" -o /tmp/gh.tar.gz; \
    printf '%s  %s\n' "$digest" /tmp/gh.tar.gz > /tmp/gh.sha256; \
    sha256sum --check /tmp/gh.sha256; \
    tar -xzf /tmp/gh.tar.gz -C /tmp --strip-components=2 "${archive}/bin/gh"

FROM ${OPEN_TERMINAL_IMAGE}
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images
USER 0:0
RUN apt-get update \
    && apt-get install -y --no-install-recommends ripgrep \
    && rm -rf /var/lib/apt/lists/*
COPY --from=release --chmod=0755 /tmp/opencode /usr/local/bin/opencode
COPY --from=release --chmod=0755 /tmp/gh /usr/local/bin/gh
ENV OPENCODE_DISABLE_AUTOUPDATE=true
# user-has-group:exempt=1001 -- restore the upstream OpenShift image's non-root user and root-group filesystem access
USER 1001
