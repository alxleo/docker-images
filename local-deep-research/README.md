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

Retire this image when upstream supports an external sign-in ([#2631](https://github.com/LearningCircuit/local-deep-research/issues/2631), [#6732](https://github.com/LearningCircuit/local-deep-research/issues/6732)). Existing databases will still need their derived passwords.
