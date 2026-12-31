"""Drive call_provider through the locked MCP SDK, with only the network replaced."""

import asyncio
import importlib.util
import json
import sys
import time
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

spec = importlib.util.spec_from_file_location("search_server_transport", Path(__file__).parents[1] / "server.py")
assert spec is not None and spec.loader is not None
server = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = server
spec.loader.exec_module(server)

OAUTH_PROVIDERS = sorted(server.LOGIN_ENDPOINTS)


class Provider:
    """One hosted MCP and its authorization server. It accepts only the refreshed token."""

    def __init__(self, provider: str, *, refresh_status: int = 200) -> None:
        self.url = httpx2.URL(server.LOGIN_ENDPOINTS[provider])
        self.issuer = server.ISSUERS[provider]
        self.refresh_status = refresh_status
        self.sent_tokens: list[str | None] = []
        self.refreshes: list[tuple[str, dict[str, list[str]]]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path.startswith("/.well-known/oauth-protected-resource"):
            resource = str(self.url.copy_with(query=None))
            return httpx2.Response(200, json={"resource": resource, "authorization_servers": [self.issuer]})
        if path.startswith("/.well-known/"):
            base = self.issuer.rstrip("/")
            metadata = {
                "issuer": self.issuer,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "response_types_supported": ["code"],
            }
            return httpx2.Response(200, json=metadata)
        if path == "/token":
            self.refreshes.append((str(request.url), parse_qs(request.content.decode())))
            if self.refresh_status != 200:
                return httpx2.Response(self.refresh_status, json={"error": "invalid_grant"})
            token = {"access_token": "fresh", "refresh_token": "rotated", "token_type": "Bearer", "expires_in": 3600}
            return httpx2.Response(200, json=token)
        self.sent_tokens.append(request.headers.get("authorization"))
        if self.sent_tokens[-1] != "Bearer fresh":
            return httpx2.Response(401, headers={"www-authenticate": "Bearer"})
        return mcp_response(request)


def mcp_response(request: httpx2.Request, results: list[dict[str, str]] | None = None) -> httpx2.Response:
    if request.method != "POST":
        return httpx2.Response(405 if request.method == "GET" else 200)
    message = json.loads(request.content)
    if "id" not in message:
        return httpx2.Response(202)
    result: dict[str, object]
    if message["method"] == "initialize":
        version = message["params"]["protocolVersion"]
        result = {"protocolVersion": version, "capabilities": {}, "serverInfo": {"name": "p", "version": "1"}}
    elif message["method"] == "tools/call":
        result = {"content": [{"type": "text", "text": "found"}]}
        if results is not None:
            result["structuredContent"] = {"results": results}
    else:
        result = {"tools": []}
    return httpx2.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})


@pytest.fixture
def connect(monkeypatch, tmp_path):
    monkeypatch.setenv("SEARCH_STATE_DIR", str(tmp_path))
    client = httpx2.AsyncClient

    def install(handler):
        monkeypatch.setattr(server.httpx2, "AsyncClient", partial(client, transport=httpx2.MockTransport(handler)))

    return install


def oauth_account(provider: str):
    seed = {
        "serverUrl": server.LOGIN_ENDPOINTS[provider],
        "clientId": "public-client",
        "accessToken": "stale",
        "refreshToken": "seed-refresh",
        "expiresAt": "2020-01-01T00:00:00Z",
    }
    return server.Account.model_validate(
        {"name": "shared", "provider": provider, "billing_mode": "free", "oauth": seed}
    )


def oauth_slot(provider: str):
    return server.Slot(provider, "shared", oauth_account(provider))


@pytest.mark.parametrize("provider", OAUTH_PROVIDERS)
@pytest.mark.parametrize("saved", [False, True], ids=["seed", "state-from-an-older-sdk"])
def test_expired_account_refreshes_at_its_issuer_and_survives_a_restart(connect, provider, saved):
    slot = oauth_slot(provider)
    path = server.OAuthStore(slot.credential).path
    if saved:
        old = {"access_token": "stale", "token_type": "Bearer", "refresh_token": "saved-refresh"}
        path.write_text(json.dumps(old | {"expires_at": time.time() - 60}))
    upstream = Provider(provider)
    connect(upstream)

    result = asyncio.run(server.call_provider(slot, {"query": "q"}))

    assert result.content[0].text == "found"
    assert "Bearer stale" not in upstream.sent_tokens
    [(url, form)] = upstream.refreshes
    assert url == f"{upstream.issuer.rstrip('/')}/token"
    assert form["refresh_token"] == ["saved-refresh" if saved else "seed-refresh"]
    assert form["client_id"] == ["public-client"]
    assert json.loads(path.read_text())["refresh_token"] == "rotated"

    asyncio.run(server.call_provider(oauth_slot(provider), {"query": "q"}))
    assert len(upstream.refreshes) == 1


def test_refresh_token_is_not_sent_to_another_issuer(connect):
    upstream = Provider("exa")
    upstream.issuer = "https://elsewhere.example"
    connect(upstream)
    with pytest.raises(BaseException) as caught:
        asyncio.run(server.call_provider(oauth_slot("exa"), {"query": "q"}))
    assert upstream.refreshes == []
    assert server.exception_failure(caught.value) == ("reconnect_required", 300)


def test_dead_account_is_skipped_for_the_next_slot(connect):
    upstream = Provider("exa", refresh_status=400)

    def handler(request):
        signed_in = "login" in request.url.params or not request.url.path.startswith("/mcp")
        return upstream(request) if signed_in else mcp_response(request)

    connect(handler)
    pool = server.SearchPool([])
    pool.slots = [oauth_slot("exa"), server.Slot("exa", "anonymous")]
    result = asyncio.run(pool.search("q", "q", 1))
    assert result["account"] == "anonymous"
    assert [attempt["status"] for attempt in result["attempts"]] == ["reconnect_required"]


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (402, {}, ("quota_exhausted", 3600)),
        (429, {"retry-after": "7"}, ("rate_limited", 7)),
        (401, {}, ("account_unavailable", 300)),
        (500, {}, None),
    ],
)
@pytest.mark.parametrize("failing", ["initialize", "tools/call"])
def test_http_status_still_selects_a_backup(connect, status, headers, expected, failing):
    def handler(request):
        if request.method == "POST" and json.loads(request.content)["method"] == failing:
            return httpx2.Response(status, headers=headers)
        return mcp_response(request)

    connect(handler)
    account = server.Account.model_validate(
        {"name": "keyed", "provider": "keenable", "billing_mode": "free", "api_key": "test-key"}
    )
    with pytest.raises(BaseException) as caught:
        asyncio.run(server.call_provider(server.Slot("keenable", "keyed", account), {"query": "q"}))
    assert server.exception_failure(caught.value) == expected


@pytest.fixture
def ask(monkeypatch, tmp_path):
    """Ask the metasearch route, with two people's keys mounted for each direct provider."""
    # Kubernetes mounts each key as a link into a hidden directory.
    (tmp_path / "..data").mkdir()
    keys = {f"{provider}_{n}": f"{provider}-key-{n}\n" for provider in server.DIRECT_URLS for n in (1, 2)}
    for name, key in (keys | {"tavily_3": "\n"}).items():
        (tmp_path / "..data" / name).write_text(key)
        (tmp_path / name).symlink_to(tmp_path / "..data" / name)
    monkeypatch.setenv("SEARCH_KEYS_DIR", str(tmp_path))
    monkeypatch.setattr(server, "pool", None)

    def get(query_string: str):
        scope = {"type": "http", "method": "GET", "path": "/search", "headers": []}
        request = server.Request(scope | {"query_string": query_string.encode()})
        response = asyncio.run(server.search_one_provider(request))
        return response.status_code, json.loads(response.body)

    return get


def test_second_account_takes_over_when_the_first_is_used_up(connect, ask):
    used_up, asked = {"tavily-key-1"}, []

    def handler(request):
        asked.append(key := request.headers["authorization"].removeprefix("Bearer "))
        if key in used_up:
            return httpx2.Response(432, json={"detail": {"error": "This request exceeds your plan's set usage limit."}})
        return httpx2.Response(200, json={"results": [{"title": "T", "url": "https://example.com", "content": "C"}]})

    connect(handler)
    found = {"title": "T", "url": "https://example.com", "content": "C", "published": None}
    for n in range(6):
        assert ask(f"provider=tavily&q={n}") == (200, {"results": [found]})
    # The used-up account is asked once, when its turn first comes.
    assert (asked.count("tavily-key-1"), asked.count("tavily-key-2")) == (1, 6)

    used_up.add("tavily-key-2")
    status, body = ask("provider=tavily&q=c")
    assert status == 503
    assert {attempt["provider"] for attempt in body["attempts"]} == {"tavily"}


def test_searches_are_shared_out_and_the_rest_stand_in_as_listed(connect, ask):
    asked, down = [], set()

    def handler(request):
        asked.append((request.url.host.split(".")[1], request.headers["x-api-key"][-1]))
        if asked[-1][0] in down:
            return httpx2.Response(500)
        return httpx2.Response(200, json={"results": [{"title": "T", "url": "https://example.com"}]})

    connect(handler)
    named = "provider=exa:4,parallel:1,tinyfish"
    for n in range(200):
        ask(f"{named}&q=question+{n}")
    count = {slot: asked.count(slot) for slot in set(asked)}
    assert count.keys() == {("exa", "1"), ("exa", "2"), ("parallel", "1"), ("parallel", "2")}
    assert 25 < count["parallel", "1"] + count["parallel", "2"] < 55
    assert abs(count["exa", "1"] - count["exa", "2"]) < 40

    # The same question goes to the same account again.
    again = [asked[n] for n in range(5)]
    asked.clear()
    for n in range(5):
        ask(f"{named}&q=question+{n}")
    assert asked == again

    down.update({"exa", "parallel"})
    orders = set()
    for n in range(20):
        asked.clear()
        assert ask(f"{named}&q=question+{n}")[0] == 200
        orders.add(tuple(dict.fromkeys(provider for provider, _ in asked)))
    # TinyFish answers at `api.search.tinyfish.ai`.
    assert orders == {("exa", "parallel", "search"), ("parallel", "exa", "search")}


@pytest.mark.parametrize(
    ("query", "offered", "engine_up", "answers"),
    [
        ("my name !exa !!g rash!", ["general", "private"], True, True),
        ("a", ["general"], True, False),
        ("a", ["general", "private"], False, False),
    ],
)
def test_a_private_search_asks_only_the_private_sources(monkeypatch, connect, query, offered, engine_up, answers):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = []

    def handler(request):
        assert request.url.host == "metasearch.example"
        if request.url.path == "/config":
            return httpx2.Response(200, json={"categories": offered})
        asked.append(dict(request.url.params))
        return httpx2.Response(200 if engine_up else 502, json={"results": [{"title": "T", "url": "https://e.com"}]})

    connect(handler)
    if answers:
        assert asyncio.run(server.search(query, private=True))["provider"] == "metasearch"
        assert asked == [{"q": "my name exa g rash!", "format": "json", "categories": "private"}]
    else:
        with pytest.raises(server.ToolError, match="Do not repeat this query"):
            asyncio.run(server.search(query, private=True))
        assert len(asked) == engine_up * ("private" in offered) + (not engine_up)
    with pytest.raises(server.ToolError, match="cannot prefer"):
        asyncio.run(server.search(query, private=True, preferred_provider="exa"))


def test_direct_requests_carry_only_what_each_provider_accepts(connect, ask):
    sent = {}

    def handler(request):
        sent[request.url.host] = json.loads(request.content)
        hit = {"title": None, "url": "https://example.com", "highlights": ["one", "two"], "publishedDate": "2004-05-06"}
        return httpx2.Response(200, json={"results": [hit]})

    connect(handler)
    status, body = ask("provider=exa&q=%22a%22+%C3%A9&time_range=week")
    ask("provider=tavily&q=%22a%22&time_range=week")

    assert (status, body["results"]) == (
        200,
        [
            {
                "title": "https://example.com",
                "url": "https://example.com",
                "content": "one two",
                "published": "2004-05-06",
            }
        ],
    )
    exa = sent["api.exa.ai"]
    # The parameters Exa documents for `lite`; it refuses the request if there is any other.
    assert exa.keys() == {"query", "objective", "numResults", "type", "contents", "startPublishedDate"}
    assert (exa["query"], exa["type"]) == ('"a" é', "lite")
    assert sent["api.tavily.com"] == {"query": '"a"', "max_results": 10, "search_depth": "basic", "time_range": "week"}


@pytest.mark.parametrize(
    ("provider", "key_header", "answer", "published", "expected"),
    [
        (
            "firecrawl",
            ("authorization", "Bearer firecrawl-key-"),
            lambda hit: {"success": True, "data": {"web": [hit | {"description": "found"}]}},
            None,
            {"query": '"a" é', "limit": 10, "highlights": {"maxCharacters": 1200}, "tbs": "qdr:w"},
        ),
        (
            "parallel",
            ("x-api-key", "parallel-key-"),
            lambda hit: {"results": [hit | {"excerpts": ["found"], "publish_date": "2004-05-06"}]},
            "2004-05-06",
            {
                "search_queries": ['"a" é'],
                "mode": "fast",
                "max_chars_total": 12000,
                "advanced_settings": {
                    "max_results": 10,
                    "source_policy": {"after_date": (datetime.now(UTC) - timedelta(days=7)).date().isoformat()},
                },
            },
        ),
        (
            "tinyfish",
            ("x-api-key", "tinyfish-key-"),
            lambda hit: {"results": [hit | {"snippet": "found", "date": "2004-05-06"}]},
            "2004-05-06",
            {"query": '"a" é', "recency_minutes": "10080"},
        ),
    ],
    ids=["firecrawl", "parallel", "tinyfish"],
)
def test_each_documented_request_and_answer(connect, ask, provider, key_header, answer, published, expected):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(200, json=answer({"title": "T", "url": "https://example.com"}))

    connect(handler)
    found = {"title": "T", "url": "https://example.com", "content": "found", "published": published}
    assert ask(f"provider={provider}&q=%22a%22+%C3%A9&time_range=week") == (200, {"results": [found]})

    [request] = seen
    assert str(request.url.copy_with(query=None)).rstrip("/") == server.DIRECT_URLS[provider]
    # Firecrawl answers from the anonymous allowance when the key is in any other header.
    assert request.headers[key_header[0]].startswith(key_header[1])
    assert (json.loads(request.content) if request.method == "POST" else dict(request.url.params)) == expected


METASEARCH = "http://metasearch.example/search"


def score_known_answer(
    payload: dict[str, object], expected_host: str, expected_thread: str
) -> Literal["invalid", "empty", "off_domain", "wrong_thread", "found"]:
    """Score the raw JSON of a strict-domain case before inspecting any fallback."""
    rows = payload.get("results")
    if payload.get("error") or not isinstance(rows, list):
        return "invalid"
    if not rows:
        return "empty"

    found = False
    for row in rows:
        if not isinstance(row, dict):
            return "invalid"
        url = row.get("url")
        if not isinstance(url, str):
            return "invalid"
        try:
            parsed = urlsplit(url)
        except ValueError:
            return "invalid"
        if parsed.scheme not in {"https", "http"} or parsed.hostname != expected_host:
            return "off_domain"
        if parsed.path == expected_thread or parsed.path.startswith(expected_thread + "/"):
            found = True
    return "found" if found else "wrong_thread"


@pytest.mark.parametrize("payload", [{}, {"results": None}, {"results": [{}]}, {"error": "unavailable", "results": []}])
def test_known_answer_distinguishes_invalid_responses_from_empty(payload):
    assert score_known_answer(payload, "www.reddit.com", "/r/cloudboats/comments/abc123") == "invalid"


@pytest.mark.parametrize(
    ("links", "verdict"),
    [
        pytest.param(["correct"], "found", id="known-thread"),
        pytest.param(["off_domain"], "off_domain", id="lookalike-host"),
        pytest.param(["correct", "off_domain"], "off_domain", id="mixed-domains"),
        pytest.param(["wrong_thread"], "wrong_thread", id="same-title-different-thread"),
        pytest.param([], "empty", id="empty-with-successful-fallback"),
    ],
)
def test_known_answer_scores_the_first_response(monkeypatch, connect, links, verdict):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    host = "www.reddit.com"
    thread = "/r/cloudboats/comments/abc123"
    # The saved Moon sails replay uses the same title for the target and distractors.
    urls = {
        "correct": f"https://{host}{thread}/moon_sails/",
        "off_domain": f"https://{host}.invalid{thread}/moon_sails/",
        "wrong_thread": f"https://{host}{thread}x/moon_sails/",
    }
    raw = {
        "results": [{"title": "Moon sails", "url": urls[link], "engines": ["yahoo", "yandex"]} for link in links],
        "unresponsive_engines": [],
    }
    primary_scores = []

    def handler(request):
        if request.url.host == "metasearch.example":
            assert request.url.params["format"] == "json"
            primary_scores.append(score_known_answer(raw, host, thread))
            return httpx2.Response(200, json=raw)
        return mcp_response(request, results=[{"title": "Moon sails", "url": urls["correct"]}])

    connect(handler)
    result = asyncio.run(server.SearchPool([]).search("Moon sails reddit comments", "find the thread", 5))

    assert primary_scores == [verdict]
    if verdict == "empty":
        assert result["provider"] != "metasearch"
        assert result["attempts"][0]["provider"] == "metasearch"
        assert result["attempts"][0]["status"] == "failed"
        assert score_known_answer(result["data"], host, thread) == "found"
        return
    assert result["provider"] == "metasearch"


@pytest.mark.parametrize(
    ("preferred", "engine_up", "providers_up", "answers", "attempts"),
    [
        (None, True, True, "metasearch", []),
        (None, False, True, "keenable", ["metasearch"]),
        ("parallel", True, True, "parallel", []),
        ("parallel", True, False, "metasearch", ["parallel", "exa", "tavily", "firecrawl", "keenable"]),
    ],
)
def test_the_metasearch_engine_answers_first_unless_a_provider_is_preferred(
    monkeypatch, connect, preferred, engine_up, providers_up, answers, attempts
):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = []

    def handler(request):
        if request.url.host != "metasearch.example":
            return mcp_response(request) if providers_up else httpx2.Response(500)
        asked.append(dict(request.url.params))
        hits = [{"title": f"T{n}", "url": f"https://example.com/{n}", "content": "C"} for n in range(9)]
        return httpx2.Response(200 if engine_up else 502, json={"results": hits})

    connect(handler)
    result = asyncio.run(server.SearchPool([]).search("a & b", "goal", 3, preferred))

    assert (result["provider"], [a["provider"] for a in result["attempts"]]) == (answers, attempts)
    if answers == "metasearch":
        assert asked == [{"q": "a & b", "format": "json"}]
        assert len(result["data"]["results"]) == 3


def test_a_provider_that_hangs_leaves_the_metasearch_engine_its_time(monkeypatch, connect):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    monkeypatch.setattr(server, "PROVIDERS_S", 0.2)
    searched = []

    async def handler(request):
        if request.url.host == "metasearch.example":
            return httpx2.Response(200, json={"results": [{"title": "T", "url": "https://example.com"}]})
        search = request.method == "POST" and json.loads(request.content)["method"] == "tools/call"
        if search:
            searched.append(request.url.host)
        if search or request.method == "DELETE":
            # The session hangs as it closes too, so a timeout arrives after the search was cancelled.
            await asyncio.sleep(0.5)
            raise httpx2.ReadTimeout("no answer", request=request)
        response = mcp_response(request)
        response.headers["mcp-session-id"] = "s"
        return response

    connect(handler)
    result = asyncio.run(server.SearchPool([]).search("q", "q", 3, "keenable"))

    assert len(searched) == 1
    assert (result["provider"], [a["status"] for a in result["attempts"]]) == ("metasearch", ["out_of_time"])


def test_the_metasearch_engine_is_never_asked_for_a_named_providers_results(monkeypatch, connect, ask):
    # The engine itself uses this route, so asking it back would never end.
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = set()

    def handler(request):
        asked.add(request.url.host)
        return httpx2.Response(500)

    connect(handler)
    assert ask("provider=tinyfish&q=a")[0] == 503
    assert asked == {"api.search.tinyfish.ai"}


@pytest.mark.parametrize("reply", [httpx2.Response(502), httpx2.Response(200, json={"results": []})])
def test_a_search_nothing_can_answer_reports_every_attempt(monkeypatch, connect, reply):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    connect(lambda request: reply if request.url.host == "metasearch.example" else httpx2.Response(500))
    result = asyncio.run(server.SearchPool([]).search("q", "q", 3))
    assert "error" in result
    assert result["attempts"][0] == {"provider": "metasearch", "account": "none", "status": "failed"}
    assert len(result["attempts"]) == 6


@pytest.mark.parametrize("fault", ["used up", "hangs"])
def test_the_next_named_provider_stands_in_when_the_first_cannot_answer(monkeypatch, connect, ask, fault):
    monkeypatch.setattr(server, "STAND_IN_S", 0.1)
    asked = []

    async def handler(request):
        asked.append(request.url.host)
        if request.url.host == "api.exa.ai":
            if fault == "hangs":
                await asyncio.sleep(5)
            return httpx2.Response(402)
        return httpx2.Response(200, json={"results": [{"title": "T", "url": "https://example.com"}]})

    connect(handler)
    status, body = ask("provider=exa,parallel,tavily&q=a")
    assert (status, body["results"][0]["url"]) == (200, "https://example.com")
    assert asked == ["api.exa.ai", "api.exa.ai", "eu.parallel.ai"]

    # The next search goes straight to the stand-in.
    assert ask("provider=exa,parallel,tavily&q=b")[0] == 200
    assert asked[3:] == ["eu.parallel.ai"]


@pytest.mark.parametrize("named", ["tavily", "tavily,exa"])
def test_a_slow_account_is_not_cut_short_when_no_other_provider_is_ready(monkeypatch, connect, ask, named):
    monkeypatch.setattr(server, "STAND_IN_S", 0.05)
    asked = []

    async def handler(request):
        asked.append(request.url.host)
        if request.url.host == "api.exa.ai":
            return httpx2.Response(402)
        await asyncio.sleep(0.2)
        return httpx2.Response(200, json={"results": [{"title": "T", "url": "https://example.com"}]})

    connect(handler)
    ask("provider=exa&q=a")  # Uses up both Exa accounts.
    asked.clear()
    assert ask(f"provider={named}&q=b")[0] == 200
    assert asked == ["api.tavily.com"]


def test_the_route_stops_asking_once_its_caller_has_gone(monkeypatch, connect, ask):
    monkeypatch.setattr(server, "HURRY_S", 0.25)
    monkeypatch.setattr(server, "STAND_IN_S", 0.1)
    asked = []

    async def handler(request):
        asked.append(request.url.host)
        await asyncio.sleep(5)

    connect(handler)
    status, body = ask("provider=exa,parallel,tinyfish,tavily&q=a")
    assert (status, [a["status"] for a in body["attempts"]]) == (503, ["too_slow", "too_slow", "out_of_time"])
    assert asked == ["api.exa.ai", "api.exa.ai", "eu.parallel.ai"]


@pytest.mark.parametrize(
    "asked",
    [
        "provider=tavily",
        "q=a",
        "provider=exa,brave&q=a",
        "provider=exa:most&q=a",
        "provider=exa&q=a&time_range=decade",
    ],
)
def test_a_request_the_route_cannot_answer_reaches_no_provider(connect, ask, asked):
    connect(lambda _request: pytest.fail("a provider was asked"))
    assert ask(asked)[0] == 400


@pytest.mark.parametrize(
    ("details", "status", "seconds"),
    [({"reason": "free_allowance_exhausted"}, "quota_exhausted", 3600), ({"limit": 30}, "rate_limited", 60)],
)
def test_tinyfish_waits_longer_for_a_used_up_day_than_a_busy_minute(connect, ask, details, status, seconds):
    refusal = {"error": {"code": "RATE_LIMIT_EXCEEDED", "message": "limit", "details": details}}
    connect(lambda _request: httpx2.Response(429, json=refusal))
    attempts = ask("provider=tinyfish&q=a")[1]["attempts"]
    assert {(a["account"], a["status"], a["retry_after_seconds"]) for a in attempts} == {
        ("tinyfish_1", status, seconds),
        ("tinyfish_2", status, seconds),
    }


def brave_slot():
    value = {"name": "own", "provider": "brave", "billing_mode": "free", "api_key": "test-key"}
    return server.Slot("brave", "own", server.Account.model_validate(value))


def test_brave_sends_its_key_and_returns_only_result_fields(connect):
    seen = []

    def handler(request):
        seen.append(request)
        hit = {"title": "T", "url": "https://example.com", "description": "D", "profile": {"img": "x"}}
        return httpx2.Response(200, json={"web": {"results": [hit]}})

    connect(handler)
    result = asyncio.run(server.call_provider(brave_slot(), server.arguments_for("brave", "a & b", "", 3)))

    assert seen[0].headers["x-subscription-token"] == "test-key"
    assert dict(seen[0].url.params) == {"q": "a & b", "count": "3"}
    assert result.structured_content == {
        "results": [{"title": "T", "url": "https://example.com", "description": "D", "age": None}]
    }


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (422, "SUBSCRIPTION_TOKEN_INVALID", ("reconnect_required", 300)),
        (422, "VALIDATION", None),
        (402, "", ("quota_exhausted", 3600)),
        (429, "RATE_LIMITED", ("rate_limited", 60)),
    ],
)
def test_brave_failures_select_a_backup_only_when_the_account_is_the_cause(connect, status, code, expected):
    connect(lambda _request: httpx2.Response(status, json={"error": {"code": code}}))
    with pytest.raises(Exception) as caught:
        asyncio.run(server.call_provider(brave_slot(), {"q": "q"}))
    assert server.exception_failure(caught.value) == expected


@pytest.mark.parametrize(
    "hits",
    [
        pytest.param([], id="empty"),
        pytest.param([{"title": "No link"}, {"url": None}, {"url": ""}], id="url-less"),
        pytest.param([{"url": " \t\n"}], id="whitespace"),
        pytest.param([{"url": 42}], id="number"),
        pytest.param([{"url": True}], id="boolean"),
        pytest.param([{"url": ["link"]}], id="array"),
        pytest.param([{"url": {"href": "link"}}], id="object"),
        pytest.param([None, "bad", 42], id="non-object-rows"),
        pytest.param([{}, {}, {}, {"url": "https://example.invalid/beyond"}], id="outside-limit"),
    ],
)
def test_no_usable_metasearch_hits_take_the_existing_fallback(monkeypatch, connect, hits):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = []

    def handler(request):
        if request.url.host == "metasearch.example":
            asked.append("metasearch")
            return httpx2.Response(200, json={"results": hits})
        if request.method == "POST" and json.loads(request.content)["method"] == "tools/call":
            asked.append("provider")
        return mcp_response(request)

    connect(handler)
    result = asyncio.run(server.SearchPool([]).search("moon sails", "moon sails", 3))
    assert asked == ["metasearch", "provider"]
    assert result["provider"] == "keenable"
    assert result["attempts"] == [{"provider": "metasearch", "account": "none", "status": "failed"}]


@pytest.mark.parametrize("invalid", [{}, {"url": "  "}, {"url": 42}, None, "bad", 42, True, []])
@pytest.mark.parametrize("position", [0, 3], ids=["before", "after"])
def test_mixed_metasearch_hits_do_not_refill_or_call_a_provider(monkeypatch, connect, invalid, position):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = []
    first = "https://example.invalid/first"
    second = "https://example.invalid/second"
    hits = [{"url": first}, {"url": second}, {"url": first}, {"url": "https://example.invalid/beyond"}]
    hits.insert(position, invalid)

    def handler(request):
        asked.append(str(request.url).split("?")[0])
        if request.url.host != "metasearch.example":
            return mcp_response(request)
        return httpx2.Response(200, json={"results": hits})

    connect(handler)
    result = asyncio.run(server.SearchPool([]).search("moon sails", "moon sails", 4))
    assert asked == [METASEARCH]
    assert result["provider"] == "metasearch"
    assert result["attempts"] == []
    assert [row["url"] for row in result["data"]["results"]] == [first, second, first]


@pytest.mark.parametrize("highlights, content", [(5, ""), ([1], ""), (["Moon", 1, "sails"], "Moon sails")])
def test_malformed_highlights_keep_the_other_hits(monkeypatch, connect, highlights, content):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    hits = [
        {"url": "https://example.invalid/odd", "highlights": highlights},
        {"url": "https://example.invalid/good", "content": "Good"},
    ]
    connect(lambda request: httpx2.Response(200, json={"results": hits}))
    result = asyncio.run(server.SearchPool([]).search("moon sails", "moon sails", 3))
    assert result["provider"] == "metasearch"
    assert [row["content"] for row in result["data"]["results"]] == [content, "Good"]


@pytest.mark.parametrize(
    "hits, expected",
    [
        pytest.param([{"title": "No link"}, {"url": " "}, {"url": True}], [], id="no-links"),
        pytest.param([None, "bad", 42], [], id="non-object-rows"),
        pytest.param([None, {"url": "https://example.invalid/keep"}, 42], ["https://example.invalid/keep"], id="mixed"),
    ],
)
def test_private_search_stops_after_private_sources(monkeypatch, connect, hits, expected):
    monkeypatch.setenv("METASEARCH_URL", METASEARCH)
    asked = []

    def handler(request):
        asked.append((request.url.host, request.url.path, request.url.params.get("categories")))
        if request.url.path == "/config":
            return httpx2.Response(200, json={"categories": ["private"]})
        return httpx2.Response(200, json={"results": hits})

    connect(handler)
    if expected:
        result = asyncio.run(server.search("moon sails", private=True))
        assert [row["url"] for row in result["data"]["results"]] == expected
    else:
        with pytest.raises(server.ToolError, match="Do not repeat this query"):
            asyncio.run(server.search("moon sails", private=True))
    assert asked == [("metasearch.example", "/config", None), ("metasearch.example", "/search", "private")]
