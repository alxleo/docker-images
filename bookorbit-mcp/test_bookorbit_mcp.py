"""Exercise the packaged HTTP server without connecting to a live library."""

import json


def test_read_only_http_discovery(docker, image_ref):
    server = docker.start(
        *docker.HARDENED,
        "--read-only",
        "--tmpfs",
        "/cache:uid=1000,gid=1000",
        "-p",
        "127.0.0.1::8000",
        "-e",
        "BOOKORBIT_URL=https://books.invalid",
        "-e",
        "BOOKORBIT_API_KEY=bok_" + "x" * 49,
        image_ref,
    )
    address = docker.host("docker", "port", server.id, "8000/tcp").strip()
    base = f"http://{address}"
    health = docker.host("curl", "-fsS", "--retry", "10", "--retry-all-errors", "--retry-delay", "1", f"{base}/health")
    assert json.loads(health)["ok"] is True

    response = docker.host(
        "curl",
        "-fsS",
        "-H",
        "Accept: application/json, text/event-stream",
        "--json",
        '{"jsonrpc":"2.0","id":1,"method":"tools/list"}',
        f"{base}/mcp",
    )
    tools = json.loads(response)["result"]["tools"]
    assert {"search_books", "get_book_text", "get_annotations"} <= {tool["name"] for tool in tools}
    assert all(tool["annotations"]["readOnlyHint"] is True for tool in tools)


def test_pdf_runtime_loads_native_canvas(docker, image_ref):
    # pdf.js needs a platform-specific optional dependency even for text extraction.
    docker.run(
        *docker.HARDENED, image_ref, "node", "--import", "pdfjs-dist/legacy/build/pdf.mjs", "--eval", "new DOMMatrix()"
    )
