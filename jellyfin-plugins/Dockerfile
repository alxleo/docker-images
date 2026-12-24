# syntax=docker/dockerfile:1.29
# An init container copies /plugins into Jellyfin's plugins folder on every start.
# Drop a plugin here when its upstream publishes it as an image.
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/alpine:3.23 AS unpack
ADD --checksum=sha256:0a3dd63434ba0da6da934dc8932aad0bbb3327fec66339400e4d081ed83edc43 https://github.com/be-nj/jellyfin-sso/releases/download/v1.12.26/jellyfin-sso_1.12.26.0.zip /zips/sso.zip
ADD --checksum=sha256:b8dc37e2f3522495e5a41d1d04d21506840f06d659ffe1189532d70e4aae5337 https://github.com/jellyfin/jellyfin-plugin-chapter-segments/releases/download/v5/chapter-segments-provider_5.0.0.0.zip /zips/chapter-segments.zip
ADD --checksum=sha256:db9d6b4e9ccfe8fb5a3fcc9c0ad29648366d9ab7e4e5c4f94cab7623674f78cb https://github.com/TheIntroDB/jellyfin-plugin/releases/download/v1.3.1.0/theintrodb_1.3.1.0.zip /zips/theintrodb.zip
ADD --checksum=sha256:8f2251ee42067b8ff32a4b3bd373879f3603bf5ebf72ccb4756cee23a51b18b0 https://github.com/jellyfin/jellyfin-plugin-opensubtitles/releases/download/v25/open-subtitles_25.0.0.0.zip /zips/open-subtitles.zip
# Without a packaged meta.json Jellyfin writes its own, with automatic updates off.
RUN mkdir /plugins && for zip in /zips/*.zip; do unzip -q "$zip" -d "/plugins/$(basename "$zip" .zip)"; done && rm -f /plugins/*/meta.json && chmod -R a+rX /plugins

FROM ghcr.io/alxleo/base-images/alpine:3.23
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images
COPY --from=unpack /plugins /plugins
# user-has-group:exempt=65534 -- Alpine ships nobody at this UID and GID.
USER 65534:65534
