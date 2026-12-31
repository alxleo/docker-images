# Manyfold native curation

| Native behavior | Fix | Retirement condition |
| --- | --- | --- |
| OAuth model merge | Existing `write` scope reaches the native merge policy; read-only and delete-only tokens stay excluded. | Upstream maps merge to its write scope. |
| Collection assignment | Resolve editable collection references into records. | Upstream fixes `ModelDeserializer.isPartOf` ([manyfold#7710](https://github.com/manyfold3d/manyfold/issues/7710)). |
| Merge collisions | Remove duplicate source files, retain distinct files with unique native IDs, fail on an unsuccessful move. | Upstream passes the same scan-after-merge checks. |
| File writeback | Copy open request streams and retain canonical filenames/MIME types. | Upstream handles unlinked Puma tempfiles and record-owned attachment metadata. |
| `websocket-driver` 0.9.2 | Replaces 0.8.2, which an unauthenticated client can crash (CVE-2026-140016). | Upstream's `Gemfile.lock` has 0.9.0 or later. |
| Alpine `glib` 2.88.4-r1 | Replaces 2.88.1 (CVE-2026-58016). | Upstream's image ships 2.88.4-r1 or later. |

This image changes the pinned application's own sources at build time. It adds no runtime patch loader, controller, service or credentials. Per-image acceptance runs native Rails requests and file operations against the built image before publication. The upstream base and image tag are pinned in the Dockerfile and `.ci.json`; update them together and remove fixes when their native checks pass.
