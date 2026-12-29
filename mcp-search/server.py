"""One read-only search tool over the official free search services."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import time
from builtins import BaseExceptionGroup
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal, NoReturn

import anyio
import httpx2
import uvicorn
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.auth import OAuthClientInformationFull, OAuthClientMetadata, OAuthToken
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent
from pydantic import AnyUrl, BaseModel, ConfigDict, Field, SecretStr, model_validator
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse

from mcp import ClientSession

Provider = Literal["keenable", "parallel", "exa", "tavily", "brave", "firecrawl", "tinyfish"]
DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}
ORDER: tuple[Provider, ...] = ("keenable", "parallel", "exa", "tavily", "brave", "firecrawl", "tinyfish")
# Seconds for all the providers together, and for the metasearch engine. Neither can use up the other's time.
PROVIDERS_S, METASEARCH_S = 70, 25
# On the `/search` route, whose caller soon stops waiting: seconds for everything, and for an account
# that another provider can stand in for.
HURRY_S, STAND_IN_S = 5.5, 2
# A provider named on the `/search` route, with its share of the searches, such as `exa:4`.
SHARE = re.compile(r"([a-z]+)(?::(\d{1,3}))?")
# Brave hosts no MCP and has no anonymous tier.
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
# With an API key, these answer in one request instead of an MCP session, as plain results.
DIRECT_URLS = {
    "exa": "https://api.exa.ai/search",
    "firecrawl": "https://api.firecrawl.dev/v2/search",
    # Parallel keeps no searches sent here, and does not train on them. Its other address may do both.
    "parallel": "https://eu.parallel.ai/v1/search",
    "tavily": "https://api.tavily.com/search",
    "tinyfish": "https://api.search.tinyfish.ai",
}
# The providers that answer without an account. Brave and TinyFish do not.
ENDPOINTS = {
    "keenable": ("https://api.keenable.ai/mcp", "search_web_pages"),
    "parallel": ("https://mcp.parallel.ai/mcp?tools=web_search", "web_search"),
    "exa": ("https://mcp.exa.ai/mcp?tools=web_search_exa", "web_search_exa"),
    "tavily": ("https://mcp.tavily.com/mcp/", "tavily_search"),
    "firecrawl": ("https://mcp.firecrawl.dev/v2/mcp", "firecrawl_search"),
}
LOGIN_ENDPOINTS = {
    "exa": "https://mcp.exa.ai/mcp?login&tools=web_search_exa",
    "tavily": "https://mcp.tavily.com/mcp",
    "firecrawl": "https://mcp.firecrawl.dev/v2/mcp-oauth",
}
# A refresh token goes only to the authorization server its provider publishes.
ISSUERS = {
    "exa": "https://auth.exa.ai",
    "tavily": "https://mcp.tavily.com/",
    "firecrawl": "https://www.firecrawl.dev",
}
QUOTA_CODES = frozenset({"daily_cap_reached", "quota_exceeded", "insufficient_credits", "credit_limit_exceeded"})
QUOTA = re.compile(
    r"quota.{0,35}(?:exceed|exhaust|reach)|(?:exceed|exhaust|reach).{0,35}quota"
    r"|insufficient.{0,15}credits|credits?.{0,25}(?:exhaust|deplet|insufficient)"
    r"|usage limit|credit limit|payment required"
    r"|(?:hourly|daily|weekly|monthly).{0,10}(?:limit|cap)",
    re.IGNORECASE,
)
RATE = re.compile(r"rate.?limit|too many requests", re.IGNORECASE)


class AccountReconnectRequired(ValueError):
    """One contributed account needs attention; the rest of the pool remains usable."""


class OAuthSeed(BaseModel):
    """Native MCPJam OAuth credential export; only public OAuth clients are supported."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)
    accessToken: SecretStr
    refreshToken: SecretStr | None = None
    clientId: str
    expiresAt: datetime
    serverUrl: str


class Account(BaseModel):
    """A voluntarily contributed, provider-side hard-capped free account."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,47}$")
    provider: Provider
    api_key: SecretStr | None = None
    oauth: OAuthSeed | None = Field(default=None, repr=False)
    billing_mode: Literal["free"]

    @model_validator(mode="after")
    def credential_required(self) -> Account:
        if (self.api_key is None) == (self.oauth is None):
            raise ValueError("An account needs exactly one API key or OAuth credential")
        if self.api_key is not None and not self.api_key.get_secret_value().strip():
            raise ValueError("An API key cannot be empty")
        if self.oauth is not None:
            from urllib.parse import urlsplit

            if self.provider not in LOGIN_ENDPOINTS:
                raise ValueError(f"{self.provider} accounts need an API key")
            expected = urlsplit(LOGIN_ENDPOINTS[self.provider])
            actual = urlsplit(self.oauth.serverUrl)
            if (actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
                raise ValueError("OAuth credentials must belong to the provider's official MCP endpoint")
        return self


def accounts_from_keys(directory: str | None) -> list[Account]:
    """One free account per file, named for its provider like `tavily_1` and holding only its API key."""
    files = sorted(Path(directory).iterdir()) if directory and Path(directory).is_dir() else []
    named = [(file, file.name.partition("_")[0]) for file in files]
    keys = [(file.name, provider, file.read_text().strip()) for file, provider in named if provider in ORDER]
    return [
        Account.model_validate({"name": name, "provider": provider, "billing_mode": "free", "api_key": key})
        for name, provider, key in keys
        if key
    ]


def accounts_from_json(value: str, keyed: list[Account] | None = None) -> list[Account]:
    raw = json.loads(value)
    if not isinstance(raw, list) or len(raw) > 32:
        raise ValueError("The shared pool must contain at most 32 free accounts")
    accounts = [Account.model_validate(item) for item in raw] + (keyed or [])
    if len({a.name for a in accounts}) != len(accounts):
        raise ValueError("Shared account names must be unique")
    seen: set[tuple[str, str]] = set()
    result = []
    for account in accounts:
        if account.api_key:
            credential = account.api_key.get_secret_value()
        elif account.oauth:
            credential = (account.oauth.refreshToken or account.oauth.accessToken).get_secret_value()
        else:
            raise ValueError("A contributed account has no credential")
        identity = (account.provider, credential)
        if identity not in seen:
            seen.add(identity)
            result.append(account)
    return result


@dataclass
class Slot:
    provider: Provider
    name: str
    credential: Account | None = field(default=None, repr=False)
    until: float = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    @property
    def direct(self) -> bool:
        return self.provider in DIRECT_URLS and self.credential is not None and self.credential.api_key is not None


def account_fingerprint(account: Account) -> str:
    material = account.model_dump_json()
    if account.api_key:
        material += account.api_key.get_secret_value()
    elif account.oauth:
        material += account.oauth.accessToken.get_secret_value()
        material += account.oauth.refreshToken.get_secret_value() if account.oauth.refreshToken else ""
    return hashlib.sha256(material.encode()).hexdigest()


def make_slots(accounts: list[Account]) -> list[Slot]:
    return [
        slot
        for provider in ORDER
        for slot in [
            *(Slot(provider, a.name, a) for a in accounts if a.provider == provider),
            *([Slot(provider, "anonymous")] if provider in ENDPOINTS else []),
        ]
    ]


def arguments_for(provider: Provider, query: str, objective: str, max_results: int) -> dict[str, object]:
    # A provider rejects text over its own limit, and that error ends the search, so shorten it here.
    if provider == "keenable":
        return {"query": query, "objective": objective[:1000], "max_results": max_results}
    if provider == "brave":
        return {"q": " ".join(query.split()[:75])[:600], "count": max_results}
    if provider == "parallel":
        return {"objective": objective, "search_queries": [query]}
    if provider == "exa":
        return {"query": query, "objective": objective[:4096], "numResults": max_results}
    if provider == "tavily":
        return {"query": query[:1500], "max_results": max_results, "search_depth": "basic"}
    return {"query": query, "objective": objective, "limit": max_results, "domainTools": False}


def retry_seconds(value: str | None, *, now: datetime | None = None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - (now or datetime.now(UTC))).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return max(1, min(seconds, 86400 * 31))


def quota_failure(
    status: int | None, message: str, *, is_error: bool, retry_after: str | None = None
) -> tuple[str, float] | None:
    """Search content mentioning quotas is never itself a failure."""
    if not is_error:
        return None
    # Tavily answers 432 when a plan is used up and 433 at its pay-as-you-go limit.
    if status in (402, 432, 433) or QUOTA.search(message):
        return "quota_exhausted", retry_seconds(retry_after) or 3600
    if status == 429 or RATE.search(message):
        return "rate_limited", retry_seconds(retry_after) or 60
    return None


def result_failure(result: CallToolResult) -> tuple[str, float] | None:
    structured = result.structured_content
    if structured is None:
        for block in result.content:
            text = getattr(block, "text", "")
            if text.startswith("{") and len(text) < 8192:
                try:
                    structured = json.loads(text)
                except ValueError:
                    continue
                if isinstance(structured, dict):
                    break
    failed = result.is_error or isinstance(structured, dict) and structured.get("success") is False
    message = " ".join(getattr(c, "text", "") for c in result.content)
    if isinstance(structured, dict):
        # Tavily reports a limit as an ordinary result, with no error flag.
        code = str(structured.get("code", ""))
        seconds = retry_seconds(str(structured.get("retry_after_seconds", "")))
        if code in QUOTA_CODES:
            return "quota_exhausted", seconds or 3600
        if RATE.search(code):
            return "rate_limited", seconds or 60
        if code and "results" not in structured:
            return ("quota_exhausted", seconds) if seconds else ("failed", 0)
        message += " " + json.dumps(structured.get("error", ""))
    return quota_failure(None, message, is_error=bool(failed)) or (("failed", 0) if failed else None)


def exception_failure(exc: BaseException) -> tuple[str, float] | None:
    if isinstance(exc, BaseExceptionGroup):
        failures = [exception_failure(child) for child in exc.exceptions]
        return next((failure for failure in failures if failure is not None), None)
    if isinstance(exc, httpx2.HTTPStatusError):
        if exc.response.status_code == 401:
            return "account_unavailable", 300
        return quota_failure(
            exc.response.status_code, "", is_error=True, retry_after=exc.response.headers.get("retry-after")
        )
    if isinstance(exc, MCPError):
        return quota_failure(exc.error.code, exc.error.message, is_error=True)
    if isinstance(exc, AccountReconnectRequired):
        return "reconnect_required", 300
    return None


def credential_headers(slot: Slot) -> dict[str, str]:
    if not slot.credential:
        return {"X-Tavily-Access-Mode": "keyless"} if slot.provider == "tavily" else {}
    if slot.credential.api_key is None:
        return {}
    key = slot.credential.api_key.get_secret_value()
    if slot.provider in ("exa", "keenable", "parallel", "tinyfish"):
        return {"x-api-key": key}
    if slot.provider == "brave":
        return {"X-Subscription-Token": key}
    # Firecrawl ignores a key in any other header and answers from the anonymous allowance.
    return {"Authorization": f"Bearer {key}"}


class OAuthStore:
    """The SDK refreshes tokens; this store keeps its refreshed state across restarts."""

    def __init__(self, account: Account) -> None:
        seed = account.oauth
        if seed is None:
            raise ValueError("OAuth seed required")
        digest = account_fingerprint(account)[:16]
        self.path = Path(os.environ.get("SEARCH_STATE_DIR", "/data")) / f"{account.name}-{digest}.json"
        self.seed = seed
        self.issuer = ISSUERS[account.provider]

    async def get_tokens(self) -> OAuthToken:
        if self.path.exists():
            value = json.loads(self.path.read_text())
        else:
            value = {
                "access_token": self.seed.accessToken.get_secret_value(),
                "refresh_token": self.seed.refreshToken.get_secret_value() if self.seed.refreshToken else None,
                "token_type": "Bearer",
                "expires_at": self.seed.expiresAt.timestamp(),
            }
        value["expires_in"] = max(0, int(value.pop("expires_at") - time.time()))
        # The SDK sends a restored token whatever its age, and Exa does not answer 401 to every stale one.
        if value["expires_in"] == 0:
            value["access_token"] = ""
        # The SDK refreshes only bound tokens; seeds and files from SDK 2.3 have no binding.
        value.setdefault("bound_issuer", self.issuer)
        value.setdefault("bound_client_id", self.seed.clientId)
        return OAuthToken.model_validate(value)

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        value = tokens.model_dump(mode="json", exclude_none=True)
        value["expires_at"] = time.time() + value.pop("expires_in", 3600)
        temporary = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as stream:
            json.dump(value, stream)
        temporary.replace(self.path)

    async def get_client_info(self) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(
            client_id=self.seed.clientId,
            token_endpoint_auth_method="none",
            redirect_uris=[AnyUrl("http://127.0.0.1/callback")],
        )

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        if client_info.client_id != self.seed.clientId or client_info.client_secret:
            raise AccountReconnectRequired("Reconnect this account using a public OAuth client")


async def reconnect_required(*_url: str) -> NoReturn:
    raise AccountReconnectRequired("The shared account requires OAuth reconnection")


async def preserve_quota_status(response: httpx2.Response) -> None:
    # The SDK otherwise discards HTTP quota status and Retry-After during JSON-RPC normalization.
    if response.status_code in (402, 429):
        response.raise_for_status()


async def call_brave(slot: Slot, arguments: dict[str, object]) -> CallToolResult:
    async with httpx2.AsyncClient(headers=credential_headers(slot), timeout=20) as http:
        response = await http.get(BRAVE_URL, params={name: str(value) for name, value in arguments.items()})
    # Brave answers a rejected key with 422, the status it also uses for a bad query.
    if response.status_code == 422 and "SUBSCRIPTION_TOKEN_INVALID" in response.text:
        raise AccountReconnectRequired("The shared Brave account needs a new API key")
    response.raise_for_status()
    found = response.json().get("web", {}).get("results", [])
    results = [{name: hit.get(name) for name in ("title", "url", "description", "age")} for hit in found]
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(results, ensure_ascii=False))],
        structured_content={"results": results},
    )


def direct_body(
    provider: Provider, query: str, objective: str, max_results: int, time_range: str | None
) -> dict[str, Any]:
    """The provider's own request, in the mode that costs least of its free allowance."""
    body: dict[str, Any]
    days = DAYS[time_range] if time_range else 0
    since = datetime.now(UTC) - timedelta(days=days)
    if provider == "firecrawl":
        body = {"query": query[:500], "limit": max_results, "highlights": {"maxCharacters": 1200}}
        if time_range:
            body["tbs"] = f"qdr:{time_range[0]}"
    elif provider == "parallel":
        settings: dict[str, Any] = {"max_results": max_results}
        if time_range:
            settings["source_policy"] = {"after_date": since.date().isoformat()}
        keywords = query[:200]
        body = {"search_queries": [keywords], "mode": "fast", "max_chars_total": 1200 * max_results}
        body["advanced_settings"] = settings
        # Parallel wants a goal only when it says more than the keywords do.
        if objective != keywords:
            body["objective"] = objective
    elif provider == "tinyfish":
        body = {"query": query}
        if objective != query:
            body["purpose"] = objective[:2000]
        if time_range:
            body["recency_minutes"] = days * 1440
    elif provider == "tavily":
        body = arguments_for(provider, query, objective, max_results)
        if time_range:
            body["time_range"] = time_range
    else:
        # Exa refuses a `lite` request that carries any parameter outside a short list.
        body = arguments_for(provider, query, objective, max_results) | {"type": "lite"}
        body["contents"] = {"highlights": {"maxCharacters": 1200}}
        if time_range:
            body["startPublishedDate"] = since.isoformat()
    return body


def plain_results(hits: list[dict[str, Any]]) -> CallToolResult:
    """The same four fields for every result, whatever its source calls them."""

    def first(hit: dict[str, Any], *names: str) -> Any:
        return next((hit[name] for name in names if hit.get(name)), None)

    def passages(hit: dict[str, Any]) -> str:
        parts = first(hit, "highlights", "excerpts")
        return " ".join(part for part in parts if isinstance(part, str)) if isinstance(parts, list) else ""

    results = [
        {
            "title": hit.get("title") or hit["url"],
            "url": hit["url"],
            "content": first(hit, "content", "description", "snippet") or passages(hit),
            "published": first(hit, "published_date", "publishedDate", "publish_date", "date"),
        }
        for hit in hits
        if hit.get("url")
    ]
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(results, ensure_ascii=False))],
        structured_content={"results": results},
    )


async def call_direct(slot: Slot, body: dict[str, Any]) -> CallToolResult:
    async with httpx2.AsyncClient(headers=credential_headers(slot), timeout=20) as http:
        if slot.provider == "tinyfish":
            response = await http.get(DIRECT_URLS[slot.provider], params=body)
        else:
            response = await http.post(DIRECT_URLS[slot.provider], json=body)
    # TinyFish answers 429 both for a busy minute and for a used-up day, and only this tells them apart.
    if response.status_code == 429 and "free_allowance_exhausted" in response.text:
        return CallToolResult(content=[], structured_content={"code": "quota_exceeded"}, is_error=True)
    response.raise_for_status()
    answer = response.json()
    return plain_results(answer["data"].get("web", []) if slot.provider == "firecrawl" else answer["results"])


def has_result_url(hit: object) -> bool:
    if not isinstance(hit, dict):
        return False
    url = hit.get("url")
    return isinstance(url, str) and bool(url.strip())


async def ask_metasearch(
    query: str, max_results: int, attempts: list[dict[str, object]], category: str | None = None
) -> dict[str, Any] | None:
    """The answer of a metasearch engine, such as SearXNG with its JSON format on. A failure is only noted."""
    url = os.environ.get("METASEARCH_URL")
    if not url:
        return None
    params = {"q": query, "format": "json"}
    with anyio.move_on_after(METASEARCH_S), suppress(Exception):
        async with httpx2.AsyncClient(timeout=METASEARCH_S) as http:
            if category:
                # SearXNG answers an unknown category from its ordinary sources, so never ask for one.
                config = await http.get(httpx2.URL(url).join("config"))
                if category not in config.raise_for_status().json()["categories"]:
                    raise LookupError(category)
                params["categories"] = category
            response = await http.get(url, params=params)
        response.raise_for_status()
        hits = response.json()["results"][:max_results]
        usable = [hit for hit in hits if has_result_url(hit)]
        if usable:
            return answered("metasearch", "none", attempts, plain_results(usable))
    attempts.append({"provider": "metasearch", "account": "none", "status": "failed"})
    return None


async def call_provider(slot: Slot, arguments: dict[str, object]) -> CallToolResult:
    if slot.provider == "brave":
        return await call_brave(slot, arguments)
    if slot.direct:
        return await call_direct(slot, arguments)
    url, tool = ENDPOINTS[slot.provider]
    auth = None
    if slot.credential and slot.credential.oauth:
        url = LOGIN_ENDPOINTS[slot.provider]
        auth = OAuthClientProvider(
            server_url=url,
            client_metadata=OAuthClientMetadata(
                redirect_uris=[AnyUrl("http://127.0.0.1/callback")], token_endpoint_auth_method="none"
            ),
            storage=OAuthStore(slot.credential),
            redirect_handler=reconnect_required,
            # Without one, the SDK raises its own error before it calls the redirect handler.
            callback_handler=reconnect_required,
        )

    async def response_hook(response: httpx2.Response) -> None:
        await preserve_quota_status(response)
        if slot.credential and slot.credential.api_key and response.status_code == 401:
            response.raise_for_status()

    async with (
        httpx2.AsyncClient(
            headers=credential_headers(slot),
            auth=auth,
            timeout=20,
            event_hooks={"response": [response_hook]},
        ) as http,
        streamable_http_client(url, http_client=http) as streams,
        ClientSession(*streams) as session,
    ):
        await session.initialize()
        result = await session.call_tool(tool, arguments, read_timeout_seconds=20)
        if not isinstance(result, CallToolResult):
            raise TypeError("The search provider did not return a completed result")
        return result


def answered(provider: str, account: str, attempts: list[dict[str, object]], result: CallToolResult) -> dict[str, Any]:
    return {
        "provider": provider,
        "account": account,
        "attempts": attempts,
        "content": [block.model_dump(mode="json", by_alias=True) for block in result.content],
        "data": result.structured_content,
    }


async def private_search(query: str, max_results: int) -> dict[str, Any]:
    """The metasearch engine's `private` sources, and nobody else when they fail."""
    attempts: list[dict[str, object]] = []
    # In SearXNG a word that starts with `!` picks its own sources, whatever the category.
    found = await ask_metasearch(re.sub(r"(?<!\S)!+", "", query), max_results, attempts, "private")
    refusal = "The private sources could not answer and no other was asked. Do not repeat this query without `private`."
    return found or {"error": refusal, "attempts": attempts}


def in_turn(query: str, shares: dict[str, int], slots: list[Slot]) -> list[Slot]:
    """The accounts to ask, in order: first the provider whose share this query falls in, then the rest as listed.

    A provider's accounts take turns too. The query decides, so asking it again gives the same answer.
    """
    pick = int.from_bytes(hashlib.sha256(query.encode()).digest()[:8])
    providers = list(shares)
    if tickets := [name for name, share in shares.items() for _ in range(share)]:
        pick, ticket = divmod(pick, len(tickets))
        providers.sort(key=lambda name: name != tickets[ticket])
    order: list[Slot] = []
    for name in providers:
        accounts = [slot for slot in slots if slot.provider == name and slot.direct]
        first = pick % len(accounts) if accounts else 0
        order += accounts[first:] + accounts[:first]
    return order


def note(asked: str, started: float, result: dict[str, Any]) -> None:
    """One log line about a search. It never holds the query."""
    who = f"{result['provider']} {result['account']}" if "error" not in result else "nobody"
    skipped = "".join(f"; {a['provider']} {a['account']} {a['status']}" for a in result["attempts"])
    print(f"{asked}: {who} answered in {time.monotonic() - started:.1f}s{skipped}", flush=True)


class SearchPool:
    def __init__(self, accounts: list[Account]) -> None:
        self.slots = make_slots(accounts)
        self.turn = 0

    def rotation(self, preferred_provider: Provider | None) -> list[Slot]:
        """Every slot, starting with the preferred provider or the one whose turn it is."""
        providers = list(dict.fromkeys(slot.provider for slot in self.slots))
        if preferred_provider in providers:
            start = providers.index(preferred_provider)
        else:
            start = self.turn % len(providers)
            self.turn += 1
        return sorted(self.slots, key=lambda slot: (providers.index(slot.provider) - start) % len(providers))

    def reload(self, accounts: list[Account]) -> None:
        def identity(slot: Slot) -> str:
            material = account_fingerprint(slot.credential) if slot.credential else "anonymous"
            return f"{slot.provider}:{slot.name}:{material}"

        previous = {identity(slot): slot for slot in self.slots}
        self.slots = [previous.get(identity(slot), slot) for slot in make_slots(accounts)]

    async def search(
        self, query: str, objective: str, max_results: int, preferred_provider: Provider | None = None
    ) -> dict[str, Any]:
        """One answer: the metasearch engine's, which combines sources, else the first from a provider.

        A preferred provider goes first, and the engine is then the last resort. Only this asks
        the engine. It may use `ask` itself, through the `/search` route.
        """
        attempts: list[dict[str, object]] = []
        if preferred_provider is None and (found := await ask_metasearch(query, max_results, attempts)):
            return found
        found = await self.ask(self.rotation(preferred_provider), query, objective, max_results)
        found["attempts"][:0] = attempts
        if "error" in found and preferred_provider is not None:
            return await ask_metasearch(query, max_results, found["attempts"]) or found
        return found

    async def ask(
        self,
        slots: list[Slot],
        query: str,
        objective: str,
        max_results: int,
        time_range: str | None = None,
        *,
        hurry: bool = False,
    ) -> dict[str, Any]:
        """One answer from the first slot that has one. `hurry` is for a caller that soon stops waiting."""
        attempts: list[dict[str, object]] = []
        # Not asyncio.timeout: it cancels once, and the SDK can lose that while it closes a hung session.
        with anyio.move_on_after(HURRY_S if hurry else PROVIDERS_S) as budget:
            for n, slot in enumerate(slots):
                # A key has no refreshed token to protect, so its searches can overlap.
                async with nullcontext() if slot.direct else slot.lock:
                    if slot.until > time.monotonic():
                        attempts.append({"provider": slot.provider, "account": slot.name, "status": "cooldown"})
                        continue
                    # An unrecognised failure sets no cooldown: the caller's own input may be the cause.
                    try:
                        if slot.direct:
                            arguments = direct_body(slot.provider, query, objective, max_results, time_range)
                        else:
                            arguments = arguments_for(slot.provider, query, objective, max_results)
                        # Cut short only when another provider is ready: a slow answer beats none.
                        now = time.monotonic()
                        spare = hurry and any(s.provider != slot.provider and s.until <= now for s in slots[n + 1 :])
                        result = None
                        with anyio.move_on_after(STAND_IN_S if spare else None):
                            result = await call_provider(slot, arguments)
                    except Exception as exc:  # noqa: BLE001 - the SDK groups exceptions from several transports
                        failure = exception_failure(exc) or ("failed", 0)
                    else:
                        if result is None:
                            # Left alone for a minute, so that an outage does not slow every search.
                            failure = ("too_slow", 60)
                        elif (failure := result_failure(result)) is None:
                            return answered(slot.provider, slot.name, attempts, result)
                    reason, cooldown = failure
                    slot.until = time.monotonic() + cooldown
                    attempts.append(
                        {
                            "provider": slot.provider,
                            "account": slot.name,
                            "status": reason,
                            "retry_after_seconds": cooldown,
                        }
                    )
        if budget.cancelled_caught:
            attempts.append({"provider": "all", "account": "none", "status": "out_of_time"})
        return {"error": "No free search provider could answer", "attempts": attempts}


def configured_pool() -> SearchPool:
    path = os.environ.get("SEARCH_ACCOUNTS_FILE")
    listed = Path(path).read_text() if path else os.environ.get("SEARCH_ACCOUNTS_JSON", "[]")
    return SearchPool(accounts_from_json(listed, accounts_from_keys(os.environ.get("SEARCH_KEYS_DIR"))))


# At INFO, the HTTP client logs every address it asks, and some hold the query.
mcp = MCPServer("automatic-search", version="0.1.0", log_level="WARNING")
# A reply that does not parse is logged whole, and it can repeat the query. `note` reports the failure.
logging.getLogger("mcp.client.streamable_http").setLevel(logging.CRITICAL)
pool: SearchPool | None = None


def current_pool() -> SearchPool:
    """The running pool, brought up to date with the stored accounts."""
    global pool
    stored = configured_pool()
    if pool is None:
        pool = stored
    else:
        pool.reload([slot.credential for slot in stored.slots if slot.credential])
    return pool


def service_token() -> str:
    path = os.environ.get("SEARCH_MCP_TOKEN_FILE")
    token = Path(path).read_text().strip() if path else os.environ.get("SEARCH_MCP_TOKEN", "")
    if len(token) < 32:
        raise ValueError("A private gateway token of at least 32 characters is required")
    return token


async def require_gateway_token(request: Request, call_next):
    if request.url.path != "/ping":
        expected = f"Bearer {service_token()}"
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(), expected.encode()):
            return PlainTextResponse(
                "Gateway authentication required", status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )
    return await call_next(request)


@mcp.tool()
async def search(
    query: str,
    objective: str = "",
    max_results: int = 5,
    preferred_provider: Provider | None = None,
    private: bool = False,
) -> dict[str, object]:
    """Search the public web using free access.

    Combines several search engines where the server has a metasearch engine, else asks one provider and
    switches provider/account when quota is exhausted. Optionally name one provider to try first; the answer
    then holds its original results.

    Set `private` when the user asks for it or the query holds their personal details. Only sources that need
    no account are asked, and they find less. If it fails, tell the user instead of repeating the query
    without `private`.
    """
    if not query.strip() or len(query) > 2000 or len(objective) > 5000 or not 1 <= max_results <= 10:
        raise ToolError("Provide a query up to 2000 characters, an objective up to 5000 characters, and 1–10 results")
    if private and preferred_provider:
        raise ToolError("A private search asks no provider, so it cannot prefer one")
    started = time.monotonic()
    if private:
        result = await private_search(query, max_results)
    else:
        result = await current_pool().search(query, objective or query, max_results, preferred_provider)
    note("private search" if private else "search", started, result)
    if "error" in result:
        raise ToolError(json.dumps(result))
    return result


@mcp.custom_route("/search", methods=["GET"], include_in_schema=False)
async def search_one_provider(request: Request) -> JSONResponse:
    """Plain results from one named provider with an account that answers, for a metasearch engine."""
    asked = request.query_params
    query, time_range = asked.get("q", "").strip(), asked.get("time_range") or None
    named = asked.get("provider", "")
    listed = [SHARE.fullmatch(part) for part in named.split(",")]
    shares = {part[1]: int(part[2] or 0) for part in listed if part}
    if not query or None in listed or not shares.keys() <= DIRECT_URLS.keys() or time_range not in (None, *DAYS):
        offered = ", ".join(DIRECT_URLS)
        return JSONResponse(
            {
                "error": f"Provide q, provider (any of {offered}, in the order to try, each with an optional "
                "`:share` of the searches to start with it) and an optional time_range"
            },
            400,
        )
    accounts = current_pool()
    slots = in_turn(query, shares, accounts.slots)
    # Without an account there is nothing to ask, which is a choice and not a failure.
    if not slots:
        return JSONResponse({"results": []})
    started = time.monotonic()
    result = await accounts.ask(slots, query[:2000], query[:2000], 10, time_range, hurry=True)
    note(named, started, result)
    if "error" in result:
        return JSONResponse(result, 503)
    return JSONResponse(result["data"])


@mcp.custom_route("/ping", methods=["GET"], include_in_schema=False)
async def ping(_request: Request) -> PlainTextResponse:
    return PlainTextResponse("pong")


if __name__ == "__main__":
    pool = configured_pool()
    service_token()
    hostname = os.environ.get("SEARCH_HOSTNAME", "localhost")
    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            allowed_hosts=["127.0.0.1:*", "localhost:*", hostname],
            allowed_origins=[f"https://{hostname}"],
        ),
    )
    app.add_middleware(BaseHTTPMiddleware, dispatch=require_gateway_token)
    # The access log would hold the query of every `/search`.
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("MCP_PORT", "8080")), access_log=False)
