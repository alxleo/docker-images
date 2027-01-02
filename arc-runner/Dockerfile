# syntax=docker/dockerfile:1.29

# Match the runner's kubectl and the etcd release selected by KWOK.
ARG KUBE_VERSION=v1.38.0
ARG ETCD_VERSION=v3.6.10

FROM scratch AS kwok-amd64
LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"
ARG KUBE_VERSION
ARG ETCD_VERSION
ADD --chmod=0644 --checksum=sha256:de50ec2634148f2682dd83842f5c601a37cca5a4ba76553b830019d6a9a8ef68 https://dl.k8s.io/release/${KUBE_VERSION}/bin/linux/amd64/kube-apiserver /kube-apiserver
ADD --chmod=0644 --checksum=sha256:f829b76c0b51be3cf9844ffc1842fc0bf7fc8be75baf661d269ea60dd9e9be9a https://dl.k8s.io/release/${KUBE_VERSION}/bin/linux/amd64/kube-controller-manager /kube-controller-manager
ADD --chmod=0644 --checksum=sha256:ed579fafab5701e3aaa95509969e7bc74776a4ae5269d32e3928408b406456ec https://github.com/etcd-io/etcd/releases/download/${ETCD_VERSION}/etcd-${ETCD_VERSION}-linux-amd64.tar.gz /etcd.tar.gz

FROM scratch AS kwok-arm64
LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"
ARG KUBE_VERSION
ARG ETCD_VERSION
ADD --chmod=0644 --checksum=sha256:cb8d1eaeaa1dafebe9693769cd0825381d5c15e756d40c998f1723eeb80d3a61 https://dl.k8s.io/release/${KUBE_VERSION}/bin/linux/arm64/kube-apiserver /kube-apiserver
ADD --chmod=0644 --checksum=sha256:e0ac3c2c28b8e46dac95a5f8154c576a1bd17b70cccc4ae31961b3acbeb75c4c https://dl.k8s.io/release/${KUBE_VERSION}/bin/linux/arm64/kube-controller-manager /kube-controller-manager
ADD --chmod=0644 --checksum=sha256:e40dc34b7a512b99c651f7700c1014e9b76e02415e2e24365b248966b173524c https://github.com/etcd-io/etcd/releases/download/${ETCD_VERSION}/etcd-${ETCD_VERSION}-linux-arm64.tar.gz /etcd.tar.gz

# This selects one of the two local scratch stages above. There is no external image tag.
# hadolint ignore=DL3006
FROM kwok-${TARGETARCH} AS kwok
LABEL org.opencontainers.image.source="https://github.com/alxleo/docker-images"

FROM ghcr.io/actions/actions-runner:2.339.1@sha256:c42d2486c3e48af611257202bf1616cceaa916d5b56d5a1c84a5a138d206e84f AS runner
FROM ghcr.io/alxleo/gitea-ci-runner:latest@sha256:2574b39e4840aef7111cade2fbebff83e4d5257fa9b039a77fffa59bf9601cf2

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
# KWOK symlinks binaries from its versioned URL cache. Keep only the extracted etcd executable.
ARG TARGETARCH
ARG KUBE_VERSION
ARG ETCD_VERSION
RUN --network=none --mount=from=kwok,target=/kwok \
    cache="$HOME/.kwok/cache/https" && \
    etcd="$cache/github.com/etcd-io/etcd/releases/download/$ETCD_VERSION" && \
    install -D -m 0755 -t "$cache/dl.k8s.io/release/$KUBE_VERSION/bin/linux/$TARGETARCH" /kwok/kube-* && \
    mkdir -p "$etcd" && \
    tar -xzf /kwok/etcd.tar.gz --strip-components=1 -C "$etcd" "etcd-$ETCD_VERSION-linux-$TARGETARCH/etcd"
CMD ["/home/runner/run.sh"]
