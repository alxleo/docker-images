# syntax=docker/dockerfile:1.29
# Upstream: https://github.com/be-nj/jellyfin-sso
# An init container copies /plugin into Jellyfin's plugins folder on every start.
# Drop this image when upstream publishes the plugin as an image.
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/alpine:3.23 AS unpack
ADD --checksum=sha256:0a3dd63434ba0da6da934dc8932aad0bbb3327fec66339400e4d081ed83edc43 https://github.com/be-nj/jellyfin-sso/releases/download/v1.12.26/jellyfin-sso_1.12.26.0.zip /plugin.zip
RUN unzip -q /plugin.zip -d /plugin && chmod -R a+rX /plugin

FROM ghcr.io/alxleo/base-images/alpine:3.23
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images
COPY --from=unpack /plugin /plugin
# user-has-group:exempt=65534 -- Alpine ships nobody at this UID and GID.
USER 65534:65534
