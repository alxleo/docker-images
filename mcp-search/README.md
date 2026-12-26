# Automatic free search

A search goes to the metasearch engine in `METASEARCH_URL`, which combines several sources. Without one, or when it fails, providers take turns: each search starts with the next provider and moves on when that one has no allowance left or fails.

| Turn | Free search pool |
| --- | --- |
| 1 | Keenable contributed accounts, then anonymous |
| 2 | Parallel contributed accounts, then anonymous |
| 3 | Exa contributed accounts, then anonymous |
| 4 | Tavily contributed accounts, then anonymous |
| 5 | Brave contributed accounts only |
| 6 | Firecrawl contributed accounts, then anonymous |
| 7 | TinyFish contributed accounts only |

| Input | Behavior |
| --- | --- |
| `query`, optional `objective`, `max_results`, `preferred_provider` | One read-only search; a preferred provider goes first without using up a turn, and the metasearch engine is then the last resort; result count is passed where supported |
| `private` | Only the metasearch engine's `private` category is asked, after checking that it has one. A word's leading `!` is dropped, because it would pick other sources. If that fails, the search fails |
| Provider quota error, including an MCP error inside HTTP 200 | Try the next account/provider and report the attempts |
| HTTP 429 / rate-limit error | Cool down that slot, honoring `Retry-After` |
| Rejected account key / OAuth reconnection needed | Skip that account temporarily; keep the shared pool usable |
| Any other failure | Send the same request to the next account/provider and report the attempt as `failed`, without a cooldown or the provider's own text |
| The metasearch engine has not answered in 25 seconds, or the providers in 70 | Stop waiting and ask the other |
| Nothing answers | MCP tool error with the attempted slots |

`METASEARCH_URL` is the search address of a metasearch engine that needs no account, such as SearXNG with its JSON format on. That engine may use the route below, because the route never asks the engine back.

`GET /search?provider=exa,parallel&q=…` returns the plain results of one provider, for a metasearch engine such as SearXNG. The rest of the list stands in, in order, when the first cannot answer. `provider=exa:4,parallel:1,tinyfish` starts four searches in five with Exa and one with Parallel, and TinyFish only stands in. The query decides which, so asking it again gives the same answer. It takes the same bearer token as the MCP endpoint.

| Request | Behavior |
| --- | --- |
| `provider` | One or more of `exa`, `firecrawl`, `parallel`, `tavily` and `tinyfish`, from accounts with an API key. Never answered by a provider it does not name |
| `time_range` | Optional `day`, `week`, `month` or `year` |
| An account is used up or failing | The next account answers, then the next provider named |
| An account takes over 2 seconds, and another provider named is ready | The same, and the slow account is left alone for a minute |
| Nothing has answered in 5.5 seconds, or every account is used up or failing | HTTP 503 with the attempts, and no more requests |
| No account stored for any of them | An empty result list |

On this route a provider's accounts take turns. An account that is used up is tried again after an hour. With an API key, Exa searches use its `lite` type and Parallel searches its `fast` mode, which cost the least credit. Parallel is asked at its [EU address](https://docs.parallel.ai/resources/eu-data-residency), which takes the same key and keeps no searches. It can refuse a new key for about an hour. Anonymous Parallel searches have no EU address.

The log has one line per search: who answered, how fast and who was skipped. It never holds the query.

`SEARCH_KEYS_DIR` is the simplest way to add an account: a directory with one file per API key, named for its provider, such as `tavily_1` and `tavily_2`. Each file declares a free account. They follow any accounts in the list below, in name order, and are also read on each search.

`SEARCH_ACCOUNTS_FILE` is a secret JSON array, read on each search so the native secret owner can add, rotate or remove accounts without restarting the service. Unchanged slots retain their cooldown and OAuth state. `SEARCH_ACCOUNTS_JSON` also supports a static environment configuration. Each entry contributes an account to **one shared pool**. Duplicate API keys/tokens are deduplicated. People must contribute accounts voluntarily, with the provider on its free plan and paid overage/automatic top-ups disabled. `billing_mode` must be `free`; this declaration does not change the provider's billing settings. Follow each provider's account rules. Brave's API terms forbid creating extra accounts to get around its limits.

| Account fields | Required value |
| --- | --- |
| `name` | Unique lower-case account label |
| `provider` | `keenable`, `parallel`, `exa`, `tavily`, `brave`, `firecrawl` or `tinyfish` |
| `billing_mode` | `free` |
| `api_key` **or** `oauth` | API key, or, for Exa, Tavily and Firecrawl, the native MCPJam `oauth login --credentials-out` export from a public OAuth client |

For OAuth, use the provider's official MCP endpoint: Exa's `/mcp?login`, Tavily's `/mcp`, or Firecrawl's `/v2/mcp-oauth`. The public-client export needs `serverUrl`, `clientId`, `accessToken`, `refreshToken` and `expiresAt`. Use the native secret owner to store it; never paste credentials into an agent chat. The MCP SDK refreshes OAuth tokens and stores refreshed state under `SEARCH_STATE_DIR` (default `/data`), which must be persistent, private and writable by UID 1000. Removing an account stops its selection after the secret file updates. Revoke its provider connection separately when withdrawing that grant. The gateway continues to own user admission; this server has no independent user enrollment. `SEARCH_MCP_TOKEN_FILE` (or `SEARCH_MCP_TOKEN`) holds the private upstream bearer token, at least 32 characters, so reaching the backend directly grants no access. `SEARCH_HOSTNAME` selects the backend Host/Origin accepted by the native SDK.
