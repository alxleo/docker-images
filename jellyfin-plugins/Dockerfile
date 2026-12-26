# syntax=docker/dockerfile:1.29
# An init container copies /plugins into Jellyfin's plugins folder on every start.
# Drop a plugin here when its upstream publishes it as an image.
# hadolint ignore=DL3049
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/alpine:3.23 AS unpack
ADD --checksum=sha256:0a3dd63434ba0da6da934dc8932aad0bbb3327fec66339400e4d081ed83edc43 https://github.com/be-nj/jellyfin-sso/releases/download/v1.12.26/jellyfin-sso_1.12.26.0.zip /zips/sso.zip
ADD --checksum=sha256:b8dc37e2f3522495e5a41d1d04d21506840f06d659ffe1189532d70e4aae5337 https://github.com/jellyfin/jellyfin-plugin-chapter-segments/releases/download/v5/chapter-segments-provider_5.0.0.0.zip /zips/chapter-segments.zip
ADD --checksum=sha256:db9d6b4e9ccfe8fb5a3fcc9c0ad29648366d9ab7e4e5c4f94cab7623674f78cb https://github.com/TheIntroDB/jellyfin-plugin/releases/download/v1.3.1.0/theintrodb_1.3.1.0.zip /zips/theintrodb.zip
ADD --checksum=sha256:8f2251ee42067b8ff32a4b3bd373879f3603bf5ebf72ccb4756cee23a51b18b0 https://github.com/jellyfin/jellyfin-plugin-opensubtitles/releases/download/v25/open-subtitles_25.0.0.0.zip /zips/open-subtitles.zip
ADD --checksum=sha256:8f727d7aa4a9c6a1e9c98a322e003825c8780479d3568679c33b9e6d9dfa94d3 https://github.com/Bakeneko/jellyfin-plugin-vod/releases/download/v5/vod_5.0.0.0.zip /zips/vod.zip
ADD --checksum=sha256:dbe472d9f1dcb3ca4ef7e3daec6c96528de7571ebf979d5a405c74a10aa2ad84 https://github.com/tescophil/jellyfin-plugin-plextv/releases/download/v1.4.22/plex-tv_1.4.22.12.zip /zips/plex-tv.zip
# Without a packaged meta.json Jellyfin writes its own, with automatic updates off.
RUN mkdir /plugins && for zip in /zips/*.zip; do unzip -q "$zip" -d "/plugins/$(basename "$zip" .zip)"; done && rm -f /plugins/*/meta.json && chmod -R a+rX /plugins

# The programs that the vod plugin runs. The zipped yt-dlp starts in place; the single file unpacks itself into /tmp on every call.
# hadolint ignore=DL3049
FROM unpack AS tools-amd64
ADD --checksum=sha256:37490532c844b62736f0625b355ef7af7f9006ffc7a7fcb51a4a0edd07294367 https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp_linux.zip /tools/yt-dlp.zip
ADD --checksum=sha256:8ce63c0f2940d01c56d01c24669876398f2308ace98791f0648e882e09cb2b63 https://github.com/denoland/deno/releases/download/v2.9.10/deno-x86_64-unknown-linux-gnu.zip /tools/deno.zip

# hadolint ignore=DL3049
FROM unpack AS tools-arm64
ADD --checksum=sha256:e8d0d7891d24b558aa8d99bcd159b0bc9673c07c85c3fb3ba492df8ebae08d16 https://github.com/yt-dlp/yt-dlp/releases/download/2026.12.12/yt-dlp_linux_aarch64.zip /tools/yt-dlp.zip
ADD --checksum=sha256:1bd35139f9c0834e9b79d251584109cbe645954262f6378de313dae527d98e2c https://github.com/denoland/deno/releases/download/v2.9.10/deno-aarch64-unknown-linux-gnu.zip /tools/deno.zip

# hadolint ignore=DL3006
FROM tools-${TARGETARCH} AS tools
RUN mkdir -p /plugins/tools/yt-dlp && unzip -q /tools/yt-dlp.zip -d /plugins/tools/yt-dlp && mv /plugins/tools/yt-dlp/yt-dlp_linux* /plugins/tools/yt-dlp/yt-dlp && unzip -q /tools/deno.zip -d /plugins/tools && chmod -R a+rX /plugins/tools && chmod a+x /plugins/tools/yt-dlp/yt-dlp /plugins/tools/deno

FROM ghcr.io/alxleo/base-images/alpine:3.23
LABEL org.opencontainers.image.source=https://github.com/alxleo/docker-images
COPY --from=tools /plugins /plugins
# user-has-group:exempt=65534 -- Alpine ships nobody at this UID and GID.
USER 65534:65534
