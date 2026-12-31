# Local Deep Research with proxy sign-in

[Upstream](https://github.com/LearningCircuit/local-deep-research) has its own accounts and [no single sign-on](https://github.com/LearningCircuit/local-deep-research/issues/2631). This image adds one file that takes the account from the reverse proxy's sign-in, such as Authentik's forward auth.

```mermaid
flowchart LR
  person["Person"] --> proxy["Reverse proxy<br/>signs the person in"]
  proxy -->|"X-Authentik-Username"| check["sign_in.py<br/>checks every request"]
  check -->|"their own session"| app["Local Deep Research<br/>one encrypted database each"]
```

| Situation | What happens |
| --- | --- |
| First visit | Their account is created and opened |
| Later visits, or after a restart | Their account is opened |
| Someone else's session is still in the browser | It is ignored, for pages, API calls and live updates |
| The proxy sends no name, two names, or one the app would not accept | Refused |
| Sign-up, password change or password sign-in | Refused |
| Signing out | A page to sign in again. End the proxy's own session to change person |

| Setting | Use |
| --- | --- |
| `LDR_SIGN_IN_SECRET` | Required, at least 32 characters. Every account's password, which is also its database key, comes from this. **Losing or changing it loses every database.** Whoever holds it can open them all. |
| `LDR_SIGN_IN_USER_HEADER` | The header that names the person. The default is `X-Authentik-Username`. |

> [!WARNING]
> Only the proxy may reach the port, and it must remove this header from what visitors send. Anyone who can set the header can open any account.

It runs as user 1000 with a read-only root. `/data`, `/tmp` and `/home/ldruser` must be writable. Before changing the upstream version, read its [upgrade notes](https://github.com/LearningCircuit/local-deep-research/blob/main/docs/deployment/upgrading.md), because databases migrate one way.

Retire the sign-in when upstream supports an external one ([#2631](https://github.com/LearningCircuit/local-deep-research/issues/2631), [#6732](https://github.com/LearningCircuit/local-deep-research/issues/6732)). Existing databases will still need their derived passwords.

## Tools for AI assistants

The same image can run a second, separate container that lets AI assistants ask questions over MCP: `python /opt/research-tools/research_tools.py`, in place of the entrypoint. It serves `/mcp` and `/ping` on port 8080.

```mermaid
flowchart LR
  assistant["AI assistant"] --> gateway["MCP gateway<br/>signs callers in"]
  gateway -->|"research"| tools["research_tools.py"]
  tools -->|"one process per question"| engine["Local Deep Research engine"]
  tools -.->|"not ready in 45 seconds:<br/>an id for research_result"| gateway
```

| Behaviour | Detail |
| --- | --- |
| Long questions | Assistants give up on a call after about a minute, and research takes longer. The call returns an id after 45 seconds, and `research_result` collects the answer |
| Limits | Two questions run at once and four wait. Each stops after 30 minutes |
| Accounts and reports | None. It needs no `LDR_SIGN_IN_SECRET` and no `/data`, and should get neither |
| Answers | Kept in memory for a day, and lost when it restarts |
| Usage | Each finished answer ends with `Usage receipt` and one JSON line. The same `run_id` identifies the answer and its receipt on every read. |
| Streamed usage | The tool process requests usage by default for the OpenAI-compatible endpoint. Set `LDR_LLM_OPENAI_ENDPOINT_STREAM_USAGE=false` for servers that reject `stream_options`. Missing usage stays unknown. |
| Journal quality check | Off, because it would download a few hundred MB for every question |

| Receipt field | Meaning |
| --- | --- |
| `elapsed_ms` | Time from submission through the end of the job, including the queue |
| `totals` and `models` | Observed Chat Completions HTTP attempts across research steps and SDK retries, grouped by requested model |
| `input`, `output`, `cache_read`, `cache_write` | Sums of reported tokens. Cache counts are part of input. Each `*_calls` gives the number of attempts reporting that field. Missing counts are null. |
| `total` | Input plus output for the `total_calls` attempts reporting both. A partial input can contribute to `input` alone. |
| `endpoint_coverage` | Complete when every observed attempt finishes successfully and reports both counts. Partial when only some usage is known, unknown when none is available. |
| `provider_coverage` | Unknown. A gateway can retry or estimate usage internally. Other client paths are outside this receipt. |

It takes the app's own `LDR_…` settings for the model and search. `RESEARCH_MAX_RUNNING` and `RESEARCH_WAIT_SECONDS` change the limits. Each running question uses about 350 MB of memory.

> [!WARNING]
> It does not check who is calling. Only a gateway that signs its callers in may reach the port, because every question costs model use.

Retire this part when upstream's own tool server supports HTTP and long-running questions.
