"""Drive the running image as two people. Usage: acceptance.py first|again"""

import json
import os
import sys

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

ADDRESS = f"127.0.0.1:{os.environ.get('LDR_WEB_PORT', '5000')}"
SITE = f"http://{ADDRESS}"
failures = []


def check(what, actual, expected):
    if actual != expected:
        failures.append(f"{what}: expected {expected!r}, got {actual!r}")


class Browser:
    """Keeps cookies by hand, because the app marks them Secure and this talks plain HTTP."""

    def __init__(self, jar=None):
        self.jar = jar if jar is not None else {}

    def send(self, method, path, person, **options):
        headers = {"X-Forwarded-Proto": "https", "Host": "research.example.com", **options.pop("headers", {})}
        if person:
            headers["X-Authentik-Username"] = person
        if self.jar:
            headers["Cookie"] = self.cookie()
        response = httpx.request(method, SITE + path, headers=headers, timeout=120, **options)
        for cookie in response.headers.get_list("set-cookie"):
            name, value = cookie.split(";")[0].split("=", 1)
            expired = "max-age=0" in cookie.lower() or "1970" in cookie
            self.jar.pop(name, None) if expired else self.jar.update({name: value})
        return response

    def cookie(self):
        return "; ".join(f"{k}={v}" for k, v in self.jar.items())

    def visit(self, path, person):
        """Follow redirects like a page load, and return the last response."""
        for _ in range(6):
            response = self.send("GET", path, person)
            if response.status_code not in (302, 303, 307):
                return response
            path = response.headers["location"].removeprefix("https://research.example.com")
        raise RuntimeError(f"{person} was redirected in a loop, last to {path}")

    def whoami(self, person):
        response = self.send("GET", "/auth/check", person)
        return response.json().get("username") if response.status_code == 200 else response.status_code


def socket_answer(person, cookie):
    """Whether live updates connect: '40' for yes, '44' for the app's refusal, or 'closed'."""
    headers = {"X-Forwarded-Proto": "https", "Cookie": cookie}
    if person:
        headers["X-Authentik-Username"] = person
    try:
        with connect(f"ws://{ADDRESS}/ws/socket.io/?EIO=4&transport=websocket", additional_headers=headers) as ws:
            ws.recv(timeout=10)
            ws.send("40")
            return ws.recv(timeout=10)[:2]
    except (WebSocketException, OSError):
        return "closed"


ada, grace = Browser(), Browser()
check("ada's page", ada.visit("/", "ada").status_code, 200)
check("grace's page", grace.visit("/", "grace").status_code, 200)
check("ada's account", ada.whoami("ada"), "ada")
check("grace's account", grace.whoami("grace"), "grace")

if sys.argv[1] == "first":
    token = ada.send("GET", "/auth/csrf-token", "ada").json()["csrf_token"]
    saved = ada.send(
        "PUT", "/settings/api/report.citation_format", "ada", json={"value": "no_hyperlinks"},
        headers={"X-CSRFToken": token, "Origin": "https://research.example.com", "Referer": "https://research.example.com/"},
    )
    check("ada saves a setting", saved.status_code, 200)


def setting(browser, person):
    response = browser.send("GET", "/settings/api/report.citation_format", person)
    return response.json().get("value") or response.json().get("settings", {}).get("value")


check("ada's setting", setting(ada, "ada"), "no_hyperlinks")
check("grace's setting", setting(grace, "grace"), "number_hyperlinks")

# One browser, two people: grace signs in where ada's session is still stored.
check("ada's session never serves grace", Browser(dict(ada.jar)).whoami("grace") in ("ada", "grace"), False)
shared = Browser(dict(ada.jar))
shared.visit("/", "grace")
check("the shared browser moves to grace", shared.whoami("grace"), "grace")
check("ada's own browser still works", ada.whoami("ada"), "ada")
twice = Browser({"session": ada.jar["session"]})
both = twice.send("GET", "/auth/check", "grace", headers={"Cookie": f"session={grace.jar['session']}; session={ada.jar['session']}"})
check("a second session cookie is ignored", "ada" in both.text, False)

# The app reads cookies in two ways, and each accepts spellings that the other does not.
hers = ada.jar["session"]
for spelling in (f"session ={hers}", f'session="\\{ord(hers[0]):03o}{hers[1:]}"', f"x=1 session={hers}", f"ldr_signed_out=1 session={hers}"):
    odd = httpx.get(SITE + "/auth/check", headers={"X-Authentik-Username": "grace", "Cookie": spelling})
    check(f"ada's session as grace, spelled {spelling[:14]!r}", (odd.status_code, "ada" in odd.text), (401, False))
    check(f"ada's live updates as grace, spelled {spelling[:14]!r}", socket_answer("grace", spelling), "44")

check("ada's live updates", socket_answer("ada", ada.cookie()), "40")
check("ada's live updates as grace", socket_answer("grace", ada.cookie()), "44")
check("live updates without a name", socket_answer(None, ada.cookie()), "closed")

for path in ("/", "/auth/login", "/auth/check", "/settings/api", "/static/css/themes.css"):
    check(f"{path} without a name", Browser(dict(ada.jar)).send("GET", path, None).status_code, 403)
check("health needs no name", Browser().send("GET", "/api/v1/health", None).status_code, 200)
for path in ("/auth/register", "/auth/register/", "/auth/register%0A", "/auth/change-password", "/auth/change-password%0A"):
    for method in ("GET", "POST"):
        check(f"{method} {path}", ada.send(method, path, "ada").status_code, 403)
for path in ("/auth/login", "/auth/login%0A"):
    check(f"a password sent to {path}", ada.send("POST", path, "ada", data={"username": "grace"}).status_code, 403)
for name in ("al", "ada grace", "ada@example.com", "ale\u00eb", "../ada"):
    refused = Browser().send("GET", "/", None, headers={"X-Authentik-Username": name.encode("latin-1")})
    check(f"the name {name!r}", refused.status_code, 403)
double = httpx.get(SITE + "/", headers=[("X-Authentik-Username", "ada"), ("X-Authentik-Username", "grace")])
check("two names", double.status_code, 403)

for target, landed in {
    "/history": "/history", "/history?q=secret": "/history", "//evil.example": "/", "https://evil.example/": "/",
    "/\\evil.example": "/", "/auth/logout": "/", "javascript:alert(1)": "/", "http://[": "/", "/caf\u00e9": "/caf%C3%A9",
}.items():
    response = Browser(dict(ada.jar)).send("GET", "/auth/login", "ada", params={"next": target})
    check(f"sign-in returns to {target}", response.headers.get("location"), landed)
    check(f"sign-in to {target} keeps a working session", "session=" in str(response.headers.get_list("set-cookie")), False)

token = grace.send("GET", "/auth/csrf-token", "grace").json()["csrf_token"]
grace.send("POST", "/auth/logout", "grace", headers={"X-CSRFToken": token, "Origin": "https://research.example.com", "Referer": "https://research.example.com/"})
page = grace.send("GET", "/auth/login", "grace")
check("signing out shows a page", (page.status_code, "You are signed out" in page.text), (200, True))
check("the signed-out browser has no account", grace.whoami("grace") == "grace", False)
grace.visit("/auth/login?again=1", "grace")
check("signing in again works", grace.whoami("grace"), "grace")

print(json.dumps({"failures": failures}, indent=1) if failures else f"{sys.argv[1]}: every check passed")
sys.exit(bool(failures))
