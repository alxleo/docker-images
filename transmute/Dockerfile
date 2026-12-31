# syntax=docker/dockerfile:1.29
# Upstream: https://github.com/transmute-app/transmute/tree/v2.5.0
# Preserve fixed-layout books, keep cleanup away from queued inputs and expire compressed outputs.
# Drop each patch when its behavior is provided by upstream.
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/alpine:3.23 AS source
# hadolint ignore=DL3018
RUN apk add --no-cache git
RUN git clone --branch v2.5.0 --depth 1 --filter=blob:none --sparse \
      https://github.com/transmute-app/transmute.git /src \
    && test "$(git -C /src rev-parse HEAD)" = 34f7dce1e49ffc7818b4f31aec9577d1beb6e0cf \
    && git -C /src sparse-checkout set backend/converters backend/background backend/db backend/api/routes
WORKDIR /src
COPY fixed-layout-epub.patch cleanup-expiry.patch /tmp/
RUN git apply /tmp/fixed-layout-epub.patch /tmp/cleanup-expiry.patch

# KindleUnpack owns KF8 reconstruction, including fixed-layout EPUB3 viewports.
ADD https://github.com/kevinhendricks/KindleUnpack.git#bf0ca6ece4e73494625e7950be3e259b6260774c /kindleunpack

# conftest:exempt=user_required -- preserve upstream startup identity; deployments own their UID
FROM ghcr.io/transmute-app/transmute:v2.5.0@sha256:aa28bf8ec758768fb233b3aa23f46feb9517b58240052111c2652f4879fcb6f6
LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"

COPY --from=source /src/backend/converters/calibre_convert.py /app/backend/converters/calibre_convert.py
COPY --from=source /src/backend/background/cleanup.py /app/backend/background/cleanup.py
COPY --from=source /src/backend/db/file_db.py /app/backend/db/file_db.py
COPY --from=source /src/backend/api/routes/jobs.py /app/backend/api/routes/jobs.py
COPY --from=source /src/backend/api/routes/compression_jobs.py /app/backend/api/routes/compression_jobs.py
# The pinned runtime is Python 3.13; install in its native module search path.
COPY --from=source /kindleunpack/lib /usr/local/lib/python3.13/site-packages/kindleunpack
COPY --from=source /kindleunpack/COPYING.txt /app/licenses/KindleUnpack-COPYING.txt
