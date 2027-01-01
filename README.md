# docker-images

Pre-built Docker images for self-hosted services. Published to `ghcr.io/alxleo/`.

## Custom Images

Auto-discovered from `*/Dockerfile`. Per-image config in optional `.ci.json` files.

| Image | Why | Remove when |
|-------|-----|-------------|
| `mcp-auth-proxy` | OAuth proxy rebuilt on Alpine with security and log fixes | Upstream's image carries the fixes listed in [its Dockerfile](mcp-auth-proxy/Dockerfile) |
| `gitea-ci-runner` | Pinned Python, Node, lint, Kubernetes, and automation CLIs for Gitea Actions | When the homelab workflows no longer need a shared job image |
| `arc-runner` | GitHub Actions runner pool image for GARM, inheriting gitea-ci-runner | When GitHub-hosted runners cover the homelab's runner pool |
| `mcp-reddit` | Custom Reddit search server backed by SearXNG and archives | Reddit restores viable personal API access |
| `finrobot-mcp` | FinRobot V2 API plus a restricted OpenAPI MCP facade | FinRobot V2 ships a supported MCP server |
| `litellm` | LiteLLM with gateway pricing, MCP admission and subscription fixes | Upstream passes the offline pricing and MCP tests |
| [`local-deep-research`](local-deep-research/) | Local Deep Research with accounts taken from the reverse proxy's sign-in, and MCP tools for AI assistants | Upstream supports an external sign-in and MCP over HTTP |
| `mcp-openbb` | OpenBB native Streamable HTTP MCP with SEC, FRED, ECB, IMF, CBOE, Nasdaq, BLS, Federal Reserve, and Yahoo Finance extensions | OpenBB ships a native image with the same policy controls |
| `transmute` | Transmute with fixed-layout book conversion, cleanup that spares queued inputs and expiry of compressed outputs | Upstream passes the native image checks |
| `open-terminal-opencode` | Upstream Open Terminal OpenShift image with the pinned OpenCode CLI for native ACP | An upstream Open Terminal OpenShift image includes OpenCode |
| `jellyfin-plugins` | Checksum-pinned Jellyfin plugins for sign-in, skip intro, subtitles, online videos and free TV channels, with the programs they run, that an init container copies into place | The upstreams publish their plugins as images |

## Retired Images

The previously published GHCR tags are available for existing pins. These images receive no new builds or security updates.

| Image | Replacement |
|-------|-------------|
| `reading-room-runner` | Use the common `arc-runner` image. |
| `mcp-brave` | Use `mcp-search`, which can ask Brave, or `@brave/brave-search-mcp-server` directly. |
| `mcp-searxng` | Ask SearXNG's own JSON API. |
| `mcp-zen` | None. Nothing used it. |
| `jellyfin-sso` | Use `jellyfin-plugins`, which holds the same plugin under `/plugins/sso`. |
| `bookorbit-mcp` | The upstream Docker Hub image supports amd64 and arm64 from v0.6.3. Set `BOOKORBIT_READ_ONLY=true` to retain read-only mode. |
| `caddy-cloudflare` | The routing tests use stock Caddy. Deployments that use plugins need their own module build. |
| `docs-hub` | Service retired. |
| `homelab-observer` | Observer workload retired. |
| `mcp-arxiv` | Run `arxiv-mcp-server` via the ToolHive fleet with its pinned Python runtime and paper storage. |
| `mcp-context7` | Use Context7's hosted MCP at `https://mcp.context7.com/mcp`, with the API key header or the provider's OAuth endpoint. [Context7 setup](https://github.com/upstash/context7/blob/master/packages/mcp/README.md) |
| `mcp-exa` | Use Exa's hosted MCP at `https://mcp.exa.ai/mcp` for web search and page fetching. [Exa setup](https://exa.ai/docs/get-started/exa-mcp) |
| `mcp-firecrawl` | Use Firecrawl's hosted MCP at `https://mcp.firecrawl.dev/v2/mcp` for scraping and crawling. [Firecrawl setup](https://docs.firecrawl.dev/mcp-server) |
| `mcp-hackernews` | None. Nothing uses it. |
| `mcp-jina` | Use Jina's hosted MCP at `https://mcp.jina.ai/v1`. `include_tools` can restrict it to reader and screenshot tools. [Jina setup](https://github.com/jina-ai/MCP) |
| `mcp-sequential-thinking` | Run `@modelcontextprotocol/server-sequential-thinking` directly or via the ToolHive fleet. |
| `mcp-tavily` | Use Tavily's hosted MCP at `https://mcp.tavily.com/mcp/` for search and extraction. [Tavily setup](https://docs.tavily.com/documentation/mcp) |
| `nixos-runner` | The GARM VM runner image is retired. |

## MCP Service Images

The build matrix reads [`mcp-images.json`](mcp-images.json). The shared legacy images follow this pattern:
- npm-based: `mcp/Dockerfile.npm` | Python-based: `mcp/Dockerfile.python`
- Shared `mcp/entrypoint.py` handles mcp-proxy startup, tool filtering, and secret injection
- Health: `GET /ping` on port `8080` (from `mcp-proxy`, validated by CI)

Custom servers can instead expose native Streamable HTTP. `mcp-reddit` does so on `/mcp`, with protocol-aware image tests and no Node.js proxy or filter packages. `mcp-slack` runs the upstream server's own transport on `/mcp` and takes its token from `SLACK_MCP_XOXP_TOKEN`. It has no health endpoint, so check the port. Its image tag keeps an `-http` suffix so that deployments of the earlier proxy image are not moved onto it by a digest update.

`mcp-openbb` runs the upstream `openbb-mcp` launcher on port `8080` at `/mcp`. It pins Core/MCP 2.0.1, the SEC/FRED/ECB/CBOE/Nasdaq/BLS/Federal Reserve extensions at 2.0.0, Yahoo Finance at 2.1.0, and IMF at 3.0.0. The runtime allow-list is `bls,cboe,ecb,federal_reserve,fred,imf,nasdaq,sec,yfinance`; CLI tools, bundled skills, `run_pipeline`, and `install_skill` are disabled. OpenBB state lives under `/home/app/.openbb_platform`; `/cache`, `/data`, and `/tmp` are writable for runtime mounts. CBOE and Nasdaq use OpenBB's native `preferences.cache_directory` setting and write their SQLite response caches under `/cache/http`; BLS metadata is shipped in the package and its request memoization is in memory. The default image settings point `cache_directory` to `/cache` and `data_directory` to `/data`; homelab may project `user_settings.json` at `/home/app/.openbb_platform/user_settings.json` with the same preferences plus provider credentials. Credentials and provider settings belong in homelab-projected files rather than the image. The pinned BLS 2.0.0 series fetcher inherits mandatory credential validation, despite upstream documentation describing the key as optional. Keyless metadata search works; series retrieval needs a BLS key or a supported upstream fix. Start it with `--app /opt/openbb-research/integration.py` and add `research` to the allowed and default tool categories for two keyless UK tools: Bank of England gilt curves and iShares gilt fund profiles.

`finrobot-mcp` uses the FinRobot V2 source at commit `2717499b8e30f242640af08c4ad9afd1113c2d45`. Run the same image with `api` for the native `finrobot.server:app` on port `8000`, or `mcp` for the thin FastMCP OpenAPI facade on port `8080` at `/mcp`. FinRobot dependencies use this image's frozen compatibility lockfile. Its allow-list contains compute POSTs, run creation/status reads, and artifact reads; settings, secrets, chat, coverage mutations, cancellation, deletion, and viewed-state writes are excluded. `runs_create` starts persistent research and LLM/provider work; callers must be trusted and deployment must limit the model consumer's scope and budget. `FINROBOT_API_URL` selects the API endpoint and `FINROBOT_CAPABILITY_TOKEN` is forwarded as `Authorization: Bearer ...` and `FINROBOT_API_HOST_HEADER` defaults to `127.0.0.1` for FinRobot's host allow-list. The MCP facade requires a separate `FINROBOT_MCP_TOKEN` bearer credential; the API capability stays private to FinRobot. Deploy the facade behind the finance gateway, which supplies the MCP credential after authorizing its client. FinRobot state persists under `/home/app/.finrobot`, with `FINROBOT_CACHE_DB_PATH` defaulting to `/cache/finrobot/data_cache.db`; mount `.secrets` and `settings.json` there from homelab infrastructure.

## ToolHive MCP Fleet

[`mcp-fleet.json`](mcp-fleet.json) describes MCP runtime configurations, including direct upstream connections and packages. It pins ToolHive, MCPJam, Node 26, Python 3.14, packages, ports, secret references, networks, mounts, and removal criteria for the workload that still depends on a legacy wrapper. Homelab can consume this catalog without inheriting image-generation or tool-filter logic; it remains responsible for secret values, host paths, Docker networks, supervision, and gateway exposure.

The ToolHive plan runs Sequential Thinking directly from its pinned upstream package. Its contract remains here as a runtime acceptance oracle.

Secret-bearing plans use ToolHive's read-only environment provider. Consumers set `TOOLHIVE_SECRETS_PROVIDER=environment` and expose only the named `TOOLHIVE_SECRET_*` variables to the ToolHive process; the catalog and rendered plan contain references, never values.

Where a reviewed contract lock exists, its tool names are also the fleet's explicit ToolHive allow-list. Changing the exposed surface therefore requires one reviewable change to both the lock and catalog instead of an opaque `FILTER_INCLUDE` or `FILTER_EXCLUDE` value inside a container.

Validate the catalog and render a consumer-neutral execution plan:

```bash
python3 scripts/toolhive-fleet.py validate
python3 scripts/toolhive-fleet.py plan
python3 scripts/toolhive-fleet.py endpoints
```

Local plans bind to loopback. A containerized gateway can render the same fleet for its Docker bridge address with `--host`; non-loopback plans fail closed unless at least one `--allowed-origin` is supplied.

Run the live Docker oracle with the exact pinned ToolHive binary:

```bash
just test-toolhive-fleet
just test-toolhive-fleet replacements  # Sequential Thinking only
```

The live test runs the pinned Sequential Thinking package on Node 26 and Arxiv on Python 3.14 through ToolHive, then connects Jina through ToolHive's native remote transport. It verifies their complete 1-, 19-, and 12-tool contracts, makes a harmless call against Sequential Thinking, and checks every handshake independently with MCPJam. The Arxiv lane also proves that an allow-list hides and rejects a blocked tool. It uses an isolated temporary ToolHive state directory and removes only its uniquely named test workloads.

The live fleet oracle uses deterministic tool contracts and MCPJam’s native `server probe` to verify initialization independently.

Jina is direct-remote. Its ToolHive secret `JINA_API_KEY` holds the bare key. ToolHive adds the `Bearer` prefix and skips OAuth discovery, and the credential stays out of the catalog, command line, and persisted workload configuration.

## Adding a New Image

1. Create a directory with a `Dockerfile`
2. Push

That's it. The CI auto-discovers images from `*/Dockerfile`. Optional `.ci.json` for non-defaults:

```json
{
  "platforms": "linux/amd64,linux/arm64",
  "watch_paths": ["test/shared-tool-smoke.sh"]
}
```

Conventions (no `.ci.json` needed): platforms=linux/amd64+linux/arm64, tag=latest. Use `watch_paths` for files outside the image context whose changes require that image's build and tests.

Tests live beside the Dockerfile in `my-image/test_my_image.py`, a pytest module that CI runs natively on each architecture against the image it just built:

```python
def test_tool_starts_unprivileged(docker, image_ref):
    docker.run(*docker.HARDENED, "--entrypoint", "tool", image_ref, "--version")
```

The fixtures in the root `conftest.py` are `image_ref` (the build under test, never a published fallback) and `docker`. `docker.run`, `docker.start` (a detached container to `exec` into, removed at teardown) and `docker.host` (a compose stack or repository script) fail with the command's full output. Every `docker run` flag is written in the test, so the hardening a check depends on sits next to it.

## CI & Automation

| Workflow | Trigger | What |
|----------|---------|------|
| **Build** | Push to main, PRs, dispatch | Auto-discover + matrix build, test, push to GHCR; gitleaks scan on PRs |
| **Lint** | Push, PRs | ruff, shellcheck, hadolint, actionlint, yamllint, zizmor, lychee |
| **Maintenance** | After the weekly mirror rebuild, dispatch | Trivy vuln scan, dockle CIS scan |
| **Mirror base images** | Weekly, dispatch | Mirrors Docker Hub base images to GHCR |

Base images mirrored to `ghcr.io/alxleo/base-images/` -- zero Docker Hub dependency for builds.

## Testing

| Suite | What | Trigger |
|-------|------|---------|
| Per-image tests | `<image>/test_<image>.py` (pytest against `IMAGE_REF`) | Image changes |
| MCP E2E stack | Stock Caddy routing and the full Caddy -> mcp-proxy -> MCP server chain | MCP runtime, Caddy fixtures, or shared CI changes |
| MCP smoke | Standalone health + MCP initialize plus tool filtering and secret tests | Legacy MCP runtime or shared CI changes |

Run the fast local preflight before pushing:

```bash
just check
```

Build and exercise one custom image with the same pytest command CI uses, or one shared MCP image from `mcp-images.json`:

```bash
just test-image mcp-auth-proxy
just test-image mcp-youtube
```

Credential-free shared MCP images get a live initialize + `tools/list` smoke test. Secret-bearing images are built without starting by default; a manifest may declare obvious non-secret `smoke_env` fixtures when the server can safely initialize without contacting its upstream provider. Pull-request CI runs the same declared image checks and protocol smoke tests against the exact image it just built. MCPJam remains useful as an independent local or deployed protocol doctor when a server needs interactive inspection.

Smokeable MCP images may also declare a checked-in `contract`. The exact-image test then requires the normalized tool names and input-schema hashes to match. Verify the same lock against any Streamable HTTP endpoint, including a ToolHive replacement:

```bash
python3 scripts/mcp-contract.py \
  --url http://127.0.0.1:8080/mcp \
  --verify mcp-contracts/mcp-youtube.json
```

Capture a reviewed baseline with `--capture <path>`. MCPJam's CLI is the independent protocol oracle (`server doctor`, `tools list`, and harmless `tools call`); the checked-in normalizer remains deterministic and dependency free.

Local prerequisites are Docker, `just`, `jq`, `uv`, and `conftest`. Targeted image tests may require additional host tools that their test module calls.
