"""Exercise the patched server with a catalog that can change after startup."""

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from fastapi.testclient import TestClient

PUBLIC_BASE = "sample/new-base"
PRIVATE_BASE = "sample/private-base"
PRIVATE_PRESET = "private-preset"
OTHER_BASE = "sample/other-connection"
NEW_BASE = "sample/became-available"

advertised = [PUBLIC_BASE, PRIVATE_BASE]
requests = []


class Provider(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def respond(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        models = advertised if self.server is shared else [OTHER_BASE]
        self.respond(
            {
                "object": "list",
                "data": [{"id": model, "object": "model", "_open_webui_shared_catalog": True} for model in models],
            }
        )

    def do_POST(self):
        incoming = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = incoming["model"]
        requests.append((self.server is shared, model))
        self.respond(
            {
                "id": "fixture-completion",
                "object": "chat.completion",
                "created": 1,
                "model": model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}],
            }
        )


def serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}/v1"


shared, shared_url = serve()
other, other_url = serve()
os.environ.update(
    OPENAI_API_BASE_URLS=f"{shared_url};{other_url}",
    OPENAI_API_KEYS="fixture-shared-key;fixture-other-key",
    OPEN_WEBUI_SHARED_CATALOG_URL=shared_url,
    ENABLE_OLLAMA_API="false",
    ENABLE_OPENAI_API="true",
    ENABLE_SIGNUP="true",
    USER_PERMISSIONS_WORKSPACE_MODELS_ACCESS="true",
    RAG_EMBEDDING_ENGINE="openai",
    RAG_OPENAI_API_BASE_URL=shared_url,
    RAG_EMBEDDING_MODEL="fixture-embedding",
    OFFLINE_MODE="true",
    WEBUI_SECRET_KEY="fixture-only-jwt-signing-material",
    CORS_ALLOW_ORIGIN="http://testserver",
)

Path(os.environ["DATA_DIR"]).mkdir(parents=True, exist_ok=True)

app = import_module("open_webui.main").app
shared_catalog = import_module("open_webui.utils.shared_catalog")

ADMIN = {"name": "Fixture admin", "email": "admin@example.com", "password": "Fixture-only-password-1"}
USER = {"name": "Fixture household", "email": "household@example.com", "password": "Fixture-only-password-2"}
OWNER = {"name": "Fixture owner", "email": "owner@example.com", "password": "Fixture-only-password-3"}


def body(response):
    assert response.is_success, f"{response.request.url.path}: {response.status_code}: {response.text[:500]}"
    return response.json()


def token(result, role):
    assert result["role"] == role
    return {"Authorization": f"Bearer {result['token']}"}


def completions(client, headers, model, endpoint="/api/chat/completions"):
    return client.post(
        endpoint, headers=headers, json={"model": model, "messages": [{"role": "user", "content": "OK?"}]}
    )


def model_ids(client, headers, endpoint="/api/models"):
    return {model["id"] for model in body(client.get(endpoint, headers=headers, params={"refresh": "true"}))["data"]}


with TestClient(app) as client:
    admin = token(body(client.post("/api/v1/auths/signup", json=ADMIN)), "admin")
    body(client.post("/api/v1/auths/add", headers=admin, json={**USER, "role": "user"}))
    body(client.post("/api/v1/auths/add", headers=admin, json={**OWNER, "role": "user"}))
    regular = token(body(client.post("/api/v1/auths/signin", json=USER)), "user")
    owner = token(body(client.post("/api/v1/auths/signin", json=OWNER)), "user")

    for model, base, creator in [(PRIVATE_BASE, None, admin), (PRIVATE_PRESET, PUBLIC_BASE, owner)]:
        body(
            client.post(
                "/api/v1/models/create",
                headers=creator,
                json={"id": model, "name": model, "base_model_id": base, "meta": {}, "params": {}, "access_grants": []},
            )
        )

    assert {PUBLIC_BASE, PRIVATE_BASE, PRIVATE_PRESET, OTHER_BASE} <= model_ids(client, admin)
    assert model_ids(client, regular) == {PUBLIC_BASE}
    assert model_ids(client, owner) == {PUBLIC_BASE, PRIVATE_PRESET}
    assert model_ids(client, regular, "/openai/models") == {PUBLIC_BASE}

    for endpoint in ("/api/chat/completions", "/openai/chat/completions"):
        assert body(completions(client, regular, PUBLIC_BASE, endpoint))["choices"][0]["message"]["content"] == "OK"
        assert requests[-1] == (True, PUBLIC_BASE)

        for model in (PRIVATE_BASE, PRIVATE_PRESET, OTHER_BASE):
            before = list(requests)
            assert not completions(client, regular, model, endpoint).is_success, (endpoint, model)
            assert requests == before, (endpoint, model, "unapproved request reached a provider")

    advertised.append(NEW_BASE)
    assert model_ids(client, regular) == {PUBLIC_BASE, NEW_BASE}
    assert body(completions(client, regular, NEW_BASE))["model"] == NEW_BASE
    assert requests[-1] == (True, NEW_BASE)

    assert body(completions(client, owner, PRIVATE_PRESET))["model"] == PUBLIC_BASE

    advertised.remove(NEW_BASE)
    assert model_ids(client, regular) == {PUBLIC_BASE}
    before = list(requests)
    assert not completions(client, regular, NEW_BASE).is_success
    assert requests == before

    for urls, expected in (([other_url, shared_url], {PUBLIC_BASE}), ([shared_url, shared_url], set())):
        body(
            client.post(
                "/openai/config/update",
                headers=admin,
                json={
                    "ENABLE_OPENAI_API": True,
                    "OPENAI_API_BASE_URLS": urls,
                    "OPENAI_API_KEYS": ["fixture-key-1", "fixture-key-2"],
                    "OPENAI_API_CONFIGS": {},
                },
            )
        )
        assert model_ids(client, regular) == expected
        if expected:
            assert body(completions(client, regular, PUBLIC_BASE))["model"] == PUBLIC_BASE
            assert requests[-1] == (True, PUBLIC_BASE)

    before = list(requests)
    with patch.object(shared_catalog, "SHARED_OPENAI_CATALOG_URL", ""):
        assert model_ids(client, regular) == set()
        assert not completions(client, regular, PUBLIC_BASE).is_success
        assert requests == before
print("Connection discovery and private preset authorization passed")
