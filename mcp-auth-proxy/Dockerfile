# Upstream: https://github.com/sigbit/mcp-auth-proxy
#
# Alpine final stage so shell-based entrypoint wrappers work (materializing
# env from Docker secret files, etc.). ~5MB over distroless/static.
#
# Runs as root. Compose short-syntax mounts secrets at mode 0640 host-uid-
# owned; a non-root UID inside the container can't read them. Effective
# security here is cap_drop:ALL + read_only + reverse-proxy isolation. If
# you need non-root, use Compose long-syntax with `uid:` to chown secrets
# on materialization.
#
# Retire the whole image for ghcr.io/sigbit/mcp-auth-proxy once upstream's
# published image has golang.org/x/net 0.64.0 or later and a binary built with
# Go 1.26.12, or 1.27.5 on the 1.27 line, or later (check both with
# `go version -m`; v2.12.0 has neither), and each patch below has met its own
# condition or is no longer needed.

ARG BUILDPLATFORM
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/golang:1.26-bookworm AS builder

ARG MCP_AUTH_PROXY_VERSION=v2.11.5

WORKDIR /src
RUN git clone --branch ${MCP_AUTH_PROXY_VERSION} --depth 1 https://github.com/sigbit/mcp-auth-proxy.git .

# Remove when upstream requires golang.org/x/net 0.64.0 or later (GO-2026-7051, GO-2026-7052).
RUN go get golang.org/x/net@v0.65.0 \
    && go mod tidy

# quiet-abort-handler: stops client disconnects logging as recovered panics.
# Remove when a release no longer logs http.ErrAbortHandler as an error
# (https://github.com/sigbit/mcp-auth-proxy/pull/272).
# stored-client-redirects: remove when upstream checks a stored client's
# redirect URI at authorization, not only at registration.
COPY quiet-abort-handler.patch stored-client-redirects.patch /tmp/
RUN git apply /tmp/quiet-abort-handler.patch /tmp/stored-client-redirects.patch \
    && go test -count=1 ./...

# Test on the native builder once, then cross-compile the static binary for each
# requested image platform. Running the test inside an emulated arm64 builder
# turns this small image's publish step into a 20+ minute QEMU job.
ARG TARGETOS
ARG TARGETARCH
RUN CGO_ENABLED=0 GOOS="$TARGETOS" GOARCH="$TARGETARCH" \
    go build -trimpath -ldflags "-w -s" -o /usr/local/bin/mcp-auth-proxy .

# conftest:exempt=healthcheck_required -- proxied behind a reverse proxy
# conftest:exempt=user_required -- runs as root to read default-mode Compose secrets (see header)
FROM ghcr.io/alxleo/base-images/alpine:3.23
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images

# ca-certificates: TLS bundle for OAuth IDP requests
# curl: typical healthcheck dependency
RUN apk add --no-cache ca-certificates curl

COPY --from=builder /usr/local/bin/mcp-auth-proxy /usr/local/bin/mcp-auth-proxy

RUN mkdir -p /data
ENV DATA_PATH=/data

ENTRYPOINT ["/usr/local/bin/mcp-auth-proxy"]
