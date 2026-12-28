"""Start Local Deep Research with accounts that come from a signed-in reverse proxy.

Upstream has no single sign-on (LearningCircuit/local-deep-research#2631), and an
account's password is also the key to its encrypted database. This wraps the app so
that the name the proxy vouches for picks the account: the first visit creates it,
later visits open it, and nobody sees a password. Each password is derived from
LDR_SIGN_IN_SECRET, so losing or changing that secret loses every database.

Only the proxy may reach the port. Anyone else could name any account.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import urllib.parse
from collections import defaultdict
from http.cookies import CookieError, SimpleCookie

import httpx
import uvicorn

USER_HEADER = os.environ.get("LDR_SIGN_IN_USER_HEADER", "X-Authentik-Username").lower().encode()
HEALTH = "/api/v1/health"
# An account made by hand could take someone's name, and a changed password would no longer be the derived one.
CLOSED = {"/auth/register", "/auth/change-password"}
# The app's own rule, narrowed to ASCII. A name is refused, never rewritten, because two could then share an account.
USERNAME = re.compile(r"[A-Za-z0-9_-]{3,64}")
SESSION_COOKIE = "session"
SIGNED_OUT = "ldr_signed_out"
SIGNED_OUT_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Signed out</title>
<style>body{font:1rem system-ui;margin:15vh auto;padding:0 1.5rem;max-width:30rem}</style>
<h1>You are signed out</h1><p><a href="/auth/login?again=1">Open Local Deep Research again</a></p></html>"""


def session_user(value):
    """The account a session cookie names. The app checks the signature; this only reads the name."""
    try:
        return json.loads(base64.b64decode(value.split(".")[0])).get("username")
    except (ValueError, AttributeError):
        return None


def own_cookies(raw, user):
    """The visitor's cookies without any session that belongs to someone else."""
    kept = []
    for pair in raw.split(";"):
        name, _, value = pair.strip().partition("=")
        if name == SESSION_COOKIE and session_user(value.strip('"')) not in (None, user):
            continue
        if name:
            kept.append(pair.strip())
    return "; ".join(kept)


def safe_next(target):
    """A path on this site. The query is dropped, so a link cannot replay research text."""
    path = urllib.parse.urlsplit(target).path if target.isprintable() and "\\" not in target else ""
    return path if path.startswith("/") and not path.startswith(("//", "/auth/")) else "/"


class SignIn:
    def __init__(self, app, secret):
        self.app = app
        self.secret = secret.encode()
        self.locks = defaultdict(asyncio.Lock)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope["path"].rstrip("/") or "/"
        if path == HEALTH:
            return await self.app(scope, receive, send)
        names = [value.decode("latin-1") for name, value in scope["headers"] if name == USER_HEADER]
        if len(names) != 1 or not USERNAME.fullmatch(names[0]) or path in CLOSED:
            return await self.refuse(scope, send)
        user = names[0]
        cookies = own_cookies("; ".join(v.decode("latin-1") for n, v in scope["headers"] if n == b"cookie"), user)
        headers = [(n, v) for n, v in scope["headers"] if n != b"cookie"]
        scope = {**scope, "headers": [*headers, (b"cookie", cookies.encode("latin-1"))] if cookies else headers}
        if scope["type"] == "http" and path == "/auth/login":
            return await self.login(scope, send, user, cookies)
        if scope["type"] == "http" and path == "/auth/logout":
            return await self.app(scope, receive, self.marking_signed_out(send))
        return await self.app(scope, receive, send)

    async def login(self, scope, send, user, cookies):
        if scope["method"] not in ("GET", "HEAD"):
            return await self.refuse(scope, send)
        query = urllib.parse.parse_qs(scope["query_string"].decode("latin-1"))
        try:
            signed_out = SIGNED_OUT in SimpleCookie(cookies) and "again" not in query
        except CookieError:
            signed_out = False
        # The app's page goes straight back to its sign-in address after signing out.
        if signed_out:
            return await reply(send, 200, SIGNED_OUT_PAGE, [("content-type", "text/html; charset=utf-8")])
        async with self.locks[user]:
            session = await self.open_account(scope, user)
        await reply(send, 303, "", [
            ("location", safe_next(query.get("next", ["/"])[0])),
            ("set-cookie", f"{SIGNED_OUT}=; Path=/; Max-Age=0"),
            *(("set-cookie", cookie) for cookie in session),
        ])

    async def open_account(self, scope, user):
        """Fill in the app's own form for this person, and return the session cookies it sets."""
        from local_deep_research.database.encrypted_db import db_manager

        passed = {"host", "user-agent", "x-forwarded-for", "x-forwarded-proto", "x-real-ip"}
        headers = {n.decode("latin-1"): v.decode("latin-1") for n, v in scope["headers"] if n.decode("latin-1") in passed}
        site = f"{scope['scheme']}://{headers.get('host', 'localhost')}"
        password = self.password(user)
        exists = await asyncio.to_thread(db_manager.user_exists, user)
        form = {"username": user, "password": password, "remember": "true"}
        if not exists:
            form |= {"confirm_password": password, "acknowledge": "true"}
        transport = httpx.ASGITransport(app=self.app, client=tuple(scope.get("client") or ("127.0.0.1", 0)))
        async with httpx.AsyncClient(transport=transport, base_url=site, headers=headers, timeout=None) as app:
            token = (await app.get("/auth/csrf-token")).json()["csrf_token"]
            response = await app.post(
                "/auth/login" if exists else "/auth/register",
                data={**form, "csrf_token": token},
                headers={"origin": site, "referer": f"{site}/auth/login"},
            )
        session = response.headers.get_list("set-cookie")
        if response.status_code != 302 or response.headers["location"] != "/" or not session:
            raise RuntimeError(f"the app refused to open an account (HTTP {response.status_code})")
        return session

    def password(self, user):
        digest = hmac.new(self.secret, f"account:{user}".encode(), hashlib.sha256).digest()
        # The suffix satisfies the app's password rules, whatever the digest holds.
        return base64.urlsafe_b64encode(digest).decode() + "aA1!"

    @staticmethod
    def marking_signed_out(send):
        async def marked(message):
            if message["type"] == "http.response.start":
                cookie = f"{SIGNED_OUT}=1; Path=/; Max-Age=60; HttpOnly; SameSite=Lax".encode()
                message = {**message, "headers": [*message.get("headers", []), (b"set-cookie", cookie)]}
            await send(message)

        return marked

    @staticmethod
    async def refuse(scope, send):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        await reply(send, 403, "This page is not available. Accounts come from this site's sign-in.\n")


async def reply(send, status, text, headers=()):
    body = text.encode()
    sent = {"content-type": "text/plain; charset=utf-8", "content-length": str(len(body)), "cache-control": "no-store"}
    pairs = [(n, v) for n, v in sent.items() if n not in dict(headers)] + list(headers)
    raw = [(n.encode(), v.encode("latin-1")) for n, v in pairs]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": body})


def main():
    secret = os.environ.pop("LDR_SIGN_IN_SECRET", "")
    if len(secret) < 32:
        raise SystemExit("LDR_SIGN_IN_SECRET must be at least 32 characters")
    serve = uvicorn.run

    def serve_signed_in(_target, **options):
        from local_deep_research.web.fastapi_app import app

        serve(SignIn(app, secret), **options)

    # Upstream's own launcher sets up logging and picks uvicorn's options. Only the app it serves changes.
    uvicorn.run = serve_signed_in
    from local_deep_research.web.app import main as upstream

    upstream()


if __name__ == "__main__":
    main()
