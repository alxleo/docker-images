# Automatic free search

Providers take turns. Each search starts with the next provider and moves on when
that one has no allowance left or fails.

| Turn | Free search pool |
| --- | --- |
| 1 | Keenable contributed accounts, then anonymous |
| 2 | Parallel contributed accounts, then anonymous |
| 3 | Exa contributed accounts, then anonymous |
| 4 | Tavily contributed accounts, then anonymous |
| 5 | Brave contributed accounts only |
| 6 | Firecrawl contributed accounts, then anonymous |

| Input | Behavior |
| --- | --- |
| `query`, optional `objective`, `max_results`, `preferred_provider` | One read-only search; a preferred provider goes first without using up a turn; result count is passed where supported |
| Provider quota error, including an MCP error inside HTTP 200 | Try the next account/provider and report the attempts |
| HTTP 429 / rate-limit error | Cool down that slot, honoring `Retry-After` |
| Rejected account key / OAuth reconnection needed | Skip that account temporarily; keep the shared pool usable |
| Any other failure | Send the same request to the next account/provider and report the attempt as `failed`, without a cooldown or the provider's own text |
| No slot answers | MCP tool error with the attempted slots |

`SEARCH_ACCOUNTS_FILE` is a secret JSON array, read on each search so the native
secret owner can add, rotate or remove accounts without restarting the service.
Unchanged slots retain their cooldown and OAuth state. `SEARCH_ACCOUNTS_JSON`
also supports a static environment configuration. Each
entry contributes an account to **one shared pool**. Duplicate API keys/tokens
are deduplicated. People must contribute accounts voluntarily, with the provider
on its free plan and paid overage/automatic top-ups disabled. `billing_mode`
must be `free`; this declaration does not change the provider's billing settings.
Follow each provider's account rules. Brave's API terms forbid creating extra
accounts to get around its limits.

| Account fields | Required value |
| --- | --- |
| `name` | Unique lower-case account label |
| `provider` | `keenable`, `parallel`, `exa`, `tavily`, `brave` or `firecrawl` |
| `billing_mode` | `free` |
| `api_key` **or** `oauth` | API key, or, for Exa, Tavily and Firecrawl, the native MCPJam `oauth login --credentials-out` export from a public OAuth client |

For OAuth, use the provider's official MCP endpoint: Exa's `/mcp?login`, Tavily's
`/mcp`, or Firecrawl's `/v2/mcp-oauth`. The public-client export needs `serverUrl`,
`clientId`, `accessToken`, `refreshToken` and `expiresAt`. Use the native secret
owner to store it; never paste credentials into an agent chat. The MCP SDK
refreshes OAuth tokens and stores refreshed state under `SEARCH_STATE_DIR`
(default `/data`), which must be persistent, private and writable by UID 1000.
Removing an account stops its selection after the secret file updates. Revoke
its provider connection separately when withdrawing that grant. The gateway
continues to own user admission; this server has no independent user enrollment.
`SEARCH_MCP_TOKEN_FILE` (or `SEARCH_MCP_TOKEN`) holds the private upstream bearer
token, at least 32 characters, so reaching the backend directly grants no access.
`SEARCH_HOSTNAME` selects the backend Host/Origin accepted by the native SDK.
