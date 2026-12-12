# syntax=docker/dockerfile:1.28

FROM ghcr.io/actions/actions-runner:2.338.2@sha256:6d0b2d80d80f143f77dcb676e50920100bbb547e39e883454d57f45ab8c31300 AS runner
FROM ghcr.io/alxleo/gitea-ci-runner:latest@sha256:08397984bf3c8df9a0e9bac933e4cb6c05726feec38e1a2e8461517f4d0e7348

LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images" \
      org.opencontainers.image.title="Disposable ARC runner" \
      org.opencontainers.image.description="Released GitHub runner with the shared homelab CI toolchain"

USER 0:0
COPY --from=runner --chown=1001:1001 /home/runner /home/runner
RUN groupadd --gid 1001 runner && \
    useradd --uid 1001 --gid 1001 --home-dir /home/runner --shell /bin/bash runner && \
    rm -rf /home/runner/k8s && \
    /home/runner/bin/installdependencies.sh && \
    apt-get update && \
    apt-get install --no-install-recommends --yes cmark-gfm fonts-noto-color-emoji libgl1 && \
    rm -rf /var/lib/apt/lists/*
# Keep the browser paired with the installed Playwright version and off the job's network path.
RUN --mount=type=bind,source=playwright-requirements.txt,target=/tmp/playwright-requirements.txt \
    uv --no-cache venv --python 3.13 --no-python-downloads /opt/playwright && \
    uv --no-cache pip install --python /opt/playwright/bin/python --only-binary :all: \
        --require-hashes -r /tmp/playwright-requirements.txt && \
    PLAYWRIGHT_BROWSERS_PATH=0 /opt/playwright/bin/python -m playwright install --with-deps --only-shell chromium && \
    rm -rf /var/lib/apt/lists/*
# The pod is disposable and runs one job, so the job owns the tool tree: a locked
# install adds versions beside the baseline in place and repoints their major and
# minor aliases, which mise also repairs when nothing new installs. Only the
# directories change hands; the baseline's files stay root-owned, and so do the
# global config and lock beside them.
RUN find /opt/mise/installs /opt/mise/shims /opt/mise/downloads -xdev -type d -exec chown 1001:1001 {} +
# A project install downloads several hundred megabytes of archives and package
# caches. The pod's /tmp is a small volume, so they go to its work volume, whose
# mount point does not exist in the image.
ENV HOME=/home/runner \
    MISE_CACHE_DIR=/home/runner/_work/.mise-cache
WORKDIR /home/runner
USER 1001:1001
CMD ["/home/runner/run.sh"]
