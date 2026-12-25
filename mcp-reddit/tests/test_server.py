"""Unit tests for the Arctic-Shift Reddit MCP (pure logic, no network).

Loads the server module by path inside a module-scoped fixture (same pattern as
the homelab repo test pattern) so an import-time failure skips cleanly
instead of aborting collection. Skips if the mcp SDK isn't installed.
"""

import asyncio
import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request

pytest.importorskip("mcp", reason="mcp SDK not installed")

SERVER = Path(__file__).parent.parent / "server.py"


@pytest.fixture(scope="module")
def server():
    spec = importlib.util.spec_from_file_location("reddit_arctic_server", SERVER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def clear_search_cache(server):
    server._search_cache.clear()


def test_ping_compatibility_route(server):
    request = Request({"type": "http", "method": "GET", "path": "/ping", "headers": []})
    response = asyncio.run(server.ping(request))

    assert response.status_code == 200
    assert response.body == b"pong"
    assert any(route.path == "/ping" for route in server.mcp.streamable_http_app().routes)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("https://www.reddit.com/r/homelab/comments/1mulwz7/the_most_favorite/", "1mulwz7"),
        ("https://old.reddit.com/r/x/comments/abc123/", "abc123"),
        ("https://reddit.com/r/x/comments/abc123/title/?ref=share&utm_source=x", "abc123"),
        ("https://redd.it/1abc234", "1abc234"),
        ("redd.it/1abc234?utm_source=share", "1abc234"),
        ("t3_1mulwz7", "1mulwz7"),
        ("1mulwz7", "1mulwz7"),
    ],
)
def test_submission_id(server, value, expected):
    assert server.submission_id(value) == expected


def test_submission_id_rejects_share_links(server):
    with pytest.raises(ValueError, match="share link"):
        server.submission_id("https://www.reddit.com/r/homelab/s/AbCdEfGhIj")


def test_format_post_includes_title_score_body(server):
    out = server._format_post(
        {
            "subreddit": "homelab",
            "title": "Title",
            "author": "u",
            "score": 5,
            "num_comments": 2,
            "permalink": "/r/homelab/comments/x/",
            "selftext": "the body",
        }
    )
    assert "r/homelab — Title" in out
    assert "score 5" in out
    assert "the body" in out


def test_post_line_compact(server):
    out = server._post_line(
        {"subreddit": "homelab", "title": "Title", "score": 5, "num_comments": 2, "permalink": "/p"}
    )
    assert "r/homelab | Title" in out
    assert "reddit.com/p" in out


def test_long_comment_gets_ellipsis(server, monkeypatch):
    def fake_get(path, params):
        if path == "/posts/ids":
            return [{"subreddit": "x", "title": "t", "author": "a", "permalink": "/p"}]
        return [{"author": "c", "score": 1, "body": "x" * (server.COMMENT_BODY_MAX + 50)}]

    monkeypatch.setattr(server, "_get", fake_get)
    out = server.read_thread("1abc234", comment_limit=5)
    assert "…" in out


def test_api_limits_capped_at_max(server, monkeypatch):
    """Arctic-Shift rejects limit>100 with HTTP 400 — every fetch must stay capped."""
    captured = {}

    def fake_get(path, params):
        captured[path] = params
        if path == "/posts/ids":
            return [{"subreddit": "x", "title": "t", "author": "a", "permalink": "/p"}]
        return []

    monkeypatch.setattr(server, "_get", fake_get)

    server.read_thread("1abc234", comment_limit=100)
    assert captured["/comments/search"]["limit"] <= server.API_MAX_LIMIT

    server.browse_subreddit("homelab", limit=500)
    assert captured["/posts/search"]["limit"] <= server.API_MAX_LIMIT

    server.browse_subreddit("homelab", limit=80, sort="top")
    assert captured["/posts/search"]["limit"] <= server.API_MAX_LIMIT


def test_browse_never_sends_text_query(server, monkeypatch):
    """Arctic-Shift's text index (query/title/selftext) is under maintenance (503)
    — browse must only ever filter by subreddit, never send those params."""
    captured = {}
    monkeypatch.setattr(server, "_get", lambda path, params: captured.update(params) or [])
    server.browse_subreddit("homelab")
    assert set(captured) <= {"subreddit", "limit", "sort"}


REMOVED = {"removed_by_category": "moderator", "title": "[ Removed by moderator ]", "score": 1}
LIVE = {"title": "Real post about docker", "selftext": "compose stack", "score": 9, "subreddit": "s", "permalink": "/p"}


def test_is_removed_classifies(server):
    assert server._is_removed(REMOVED) is True
    assert server._is_removed({"title": "[deleted]"}) is True
    assert server._is_removed(LIVE) is False


def test_browse_filters_removed_posts(server, monkeypatch):
    monkeypatch.setattr(server, "_get", lambda path, params: [REMOVED, LIVE, dict(REMOVED)])
    out = server.browse_subreddit("s")
    assert "Removed by moderator" not in out
    assert "Real post about docker" in out


def test_browse_all_removed_returns_empty_msg(server, monkeypatch):
    monkeypatch.setattr(server, "_get", lambda path, params: [REMOVED, dict(REMOVED)])
    assert server.browse_subreddit("selfhosted") == "No posts found in r/selfhosted."


class _FakeResp:
    def __init__(self, results):
        self._results = results

    def raise_for_status(self):
        pass

    def json(self):
        return {"results": self._results}


SEARX = [
    {"url": "https://www.reddit.com/r/selfhosted/comments/abc123/title/", "title": "First hit"},
    {"url": "https://www.reddit.com/r/homelab/comments/def456/x/", "title": "Second hit"},
    {"url": "https://www.reddit.com/user/spez", "title": "not a thread"},  # non-thread → dropped
    {"url": "https://www.reddit.com/r/selfhosted/comments/abc123/dup/", "title": "dup"},  # same id → deduped
]

def _mock_searxng(monkeypatch, server, results):
    monkeypatch.setattr(server._client, "get", lambda url, params=None: _FakeResp(results))


def test_searxng_reddit_parses_dedups_drops_nonthreads(server, monkeypatch):
    _mock_searxng(monkeypatch, server, SEARX)
    hits = server._searxng_reddit("q", "", 10)
    assert [h["id"] for h in hits] == ["abc123", "def456"]
    assert hits[0]["subreddit"] == "selfhosted"


def test_subreddit_search_drops_hits_from_other_subreddits(server, monkeypatch):
    _mock_searxng(monkeypatch, server, SEARX)
    assert [h["id"] for h in server._searxng_reddit("q", "SelfHosted", 10)] == ["abc123"]


def test_searxng_query_uses_terms_supported_by_available_engines(server, monkeypatch):
    seen = {}

    def routed(url, params=None):
        seen["params"] = params
        return _FakeResp(SEARX)

    monkeypatch.setattr(server._client, "get", routed)
    server._searxng_reddit("homelab", "", 10)
    assert seen["params"]["q"] == "homelab reddit comments"
    assert "site:" not in seen["params"]["q"]


def test_search_enriches_hits_and_falls_back_to_stub(server, monkeypatch):
    _mock_searxng(monkeypatch, server, SEARX[:2])
    # Arctic-Shift indexed abc123 (live data) but not def456 (→ SearXNG stub)
    monkeypatch.setattr(
        server,
        "_get",
        lambda path, params: [
            {
                "id": "abc123",
                "subreddit": "selfhosted",
                "title": "Enriched",
                "score": 42,
                "num_comments": 7,
                "permalink": "/r/selfhosted/comments/abc123/",
            },
        ],
    )
    out = server.search_reddit("q")
    assert "score 42" in out and "Enriched" in out  # enriched hit
    assert "Second hit" in out and "score ?" in out  # stub fallback keeps SearXNG title


def test_search_unavailable_when_searxng_down(server, monkeypatch):
    def boom(url, params=None):
        raise server.httpx2.HTTPError("connection refused")

    monkeypatch.setattr(server._client, "get", boom)
    assert server.search_reddit("q") == server.SEARCH_UNAVAILABLE


def test_search_unavailable_on_non_json_body(server, monkeypatch):
    class _HtmlResp:
        def raise_for_status(self):
            pass

        def json(self):
            raise ValueError("Expecting value")  # what resp.json() raises on an HTML error page

    monkeypatch.setattr(server._client, "get", lambda url, params=None: _HtmlResp())
    assert server.search_reddit("q") == server.SEARCH_UNAVAILABLE


def test_search_falls_back_to_pullpush_when_searxng_down(server, monkeypatch):
    """SearXNG down → PullPush serves native posts, labelled as a dated archive."""
    pp_post = {
        "subreddit": "selfhosted",
        "title": "Archived NAS build",
        "score": 55,
        "num_comments": 12,
        "permalink": "/r/selfhosted/comments/old1/",
    }

    class _PPResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [pp_post]}

    def routed_get(url, params=None):
        if "pullpush" in url:
            return _PPResp()
        raise server.httpx2.HTTPError("searxng down")

    monkeypatch.setattr(server._client, "get", routed_get)
    out = server.search_reddit("nas")
    assert server.PULLPUSH_STALE_NOTE in out
    assert "Archived NAS build" in out and "score 55" in out


def test_search_falls_back_to_pullpush_when_searxng_has_no_reddit_hits(server, monkeypatch):
    pp_post = {
        "subreddit": "homelab",
        "title": "Archived homelab build",
        "score": 21,
        "num_comments": 8,
        "permalink": "/r/homelab/comments/old2/",
    }

    class _PPResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": [pp_post]}

    def routed_get(url, params=None):
        return _PPResp() if "pullpush" in url else _FakeResp([])

    monkeypatch.setattr(server._client, "get", routed_get)
    out = server.search_reddit("homelab")
    assert server.PULLPUSH_STALE_NOTE in out
    assert "Archived homelab build" in out and "score 21" in out


def test_search_reports_unavailable_when_both_backends_have_no_results(server, monkeypatch):
    _mock_searxng(monkeypatch, server, [])
    assert server.search_reddit("obscure", subreddit="homelab") == server.SEARCH_UNAVAILABLE


def test_search_sort_top_ranks_by_score(server, monkeypatch):
    _mock_searxng(monkeypatch, server, SEARX[:2])
    monkeypatch.setattr(
        server,
        "_get",
        lambda path, params: [
            {"id": "abc123", "subreddit": "s", "title": "low", "score": 3, "permalink": "/a"},
            {"id": "def456", "subreddit": "s", "title": "high", "score": 99, "permalink": "/b"},
        ],
    )
    out = server.search_reddit("q", sort="top")
    assert out.index("high") < out.index("low")


def test_repeated_search_uses_short_cache(server, monkeypatch):
    calls = 0

    def routed(url, params=None):
        nonlocal calls
        calls += 1
        return _FakeResp(SEARX)

    monkeypatch.setattr(server._client, "get", routed)
    monkeypatch.setattr(server, "_get", lambda path, params: [])
    first = server.search_reddit("docker")
    second = server.search_reddit("docker")
    assert second == first
    assert calls == 1


def test_concurrent_searches_share_one_upstream_request(server, monkeypatch):
    calls = 0

    def routed(url, params=None):
        nonlocal calls
        calls += 1
        return _FakeResp(SEARX)

    monkeypatch.setattr(server._client, "get", routed)
    monkeypatch.setattr(server, "_get", lambda path, params: [])
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: server.search_reddit("docker"), range(2)))
    assert results[0] == results[1]
    assert calls == 1


def _mock_archive(monkeypatch, server, status, body, searx=()):
    """Answer Arctic-Shift with a fixed response over the real client; SearXNG keeps working."""

    def handler(request):
        if request.url.host == "arctic-shift.photon-reddit.com":
            return server.httpx2.Response(status, text=body, headers={"location": str(request.url)})
        return server.httpx2.Response(200, json={"results": list(searx)})

    client = server.httpx2.Client(transport=server.httpx2.MockTransport(handler))
    monkeypatch.setattr(server, "_client", client)


ARCHIVE_OUTAGES = pytest.mark.parametrize(
    "status,body",
    [
        (301, ""),  # redirect to itself
        (500, '{"data": null, "error": "Technical difficulties"}'),
        (200, "<html>maintenance</html>"),
    ],
)


@ARCHIVE_OUTAGES
def test_search_survives_archive_outage(server, monkeypatch, status, body):
    _mock_archive(monkeypatch, server, status, body, SEARX)
    out = server.search_reddit("docker", sort="top")
    assert out.startswith(server.UNENRICHED_NOTE)
    assert "First hit" in out and "https://reddit.com/r/selfhosted/comments/abc123/title/" in out


@ARCHIVE_OUTAGES
def test_reads_name_the_reddit_page_during_archive_outage(server, monkeypatch, status, body):
    _mock_archive(monkeypatch, server, status, body)
    with pytest.raises(ToolError, match=r"https://www\.reddit\.com/comments/abc123/ "):
        server.read_thread("https://www.reddit.com/r/selfhosted/comments/abc123/title/")
    with pytest.raises(ToolError, match=r"https://www\.reddit\.com/r/homelab/new/ "):
        server.browse_subreddit("homelab")


def test_rejected_request_is_not_reported_as_an_outage(server, monkeypatch):
    _mock_archive(monkeypatch, server, 400, '{"error": "bad subreddit"}')
    with pytest.raises(server.httpx2.HTTPStatusError):
        server.browse_subreddit("not a subreddit")
