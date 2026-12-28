# syntax=docker/dockerfile:1.29
# Upstream: https://github.com/transmute-app/transmute/tree/v2.5.0
# Preserve fixed-layout books and set the quality and retention defaults.
# Drop each patch when its behavior is provided by upstream.
FROM --platform=$BUILDPLATFORM ghcr.io/alxleo/base-images/node:26-alpine AS frontend
# hadolint ignore=DL3018
RUN apk add --no-cache git
RUN git clone --branch v2.5.0 --depth 1 --filter=blob:none --sparse \
      https://github.com/transmute-app/transmute.git /src \
    && test "$(git -C /src rev-parse HEAD)" = 34f7dce1e49ffc7818b4f31aec9577d1beb6e0cf \
    && git -C /src sparse-checkout set frontend backend/converters backend/background backend/db backend/services backend/api/routes
WORKDIR /src
COPY fixed-layout-epub.patch retention-quality.patch /tmp/
RUN git apply /tmp/fixed-layout-epub.patch /tmp/retention-quality.patch
WORKDIR /src/frontend
RUN npm ci && npm run build

# KindleUnpack owns KF8 reconstruction, including fixed-layout EPUB3 viewports.
ADD https://github.com/kevinhendricks/KindleUnpack.git#bf0ca6ece4e73494625e7950be3e259b6260774c /kindleunpack

# conftest:exempt=user_required -- preserve upstream startup identity; deployments own their UID
FROM ghcr.io/transmute-app/transmute:v2.5.0@sha256:aa28bf8ec758768fb233b3aa23f46feb9517b58240052111c2652f4879fcb6f6
LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"

COPY --from=frontend /src/frontend/dist /app/frontend/dist
COPY --from=frontend /src/backend/converters/calibre_convert.py /app/backend/converters/calibre_convert.py
COPY --from=frontend /src/backend/background/cleanup.py /app/backend/background/cleanup.py
COPY --from=frontend /src/backend/db/settings_db.py /app/backend/db/settings_db.py
COPY --from=frontend /src/backend/db/file_db.py /app/backend/db/file_db.py
COPY --from=frontend /src/backend/services/conversion_service.py /app/backend/services/conversion_service.py
COPY --from=frontend /src/backend/api/routes/jobs.py /app/backend/api/routes/jobs.py
COPY --from=frontend /src/backend/api/routes/compression_jobs.py /app/backend/api/routes/compression_jobs.py
COPY --from=frontend /src/backend/api/routes/settings.py /app/backend/api/routes/settings.py
# The pinned runtime is Python 3.13; install in its native module search path.
COPY --from=frontend /kindleunpack/lib /usr/local/lib/python3.13/site-packages/kindleunpack
COPY --from=frontend /kindleunpack/COPYING.txt /app/licenses/KindleUnpack-COPYING.txt
