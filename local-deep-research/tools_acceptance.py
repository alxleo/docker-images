"""Ask the running tool server questions, like an assistant would, with a stand-in model and search engine.

The server must use http://127.0.0.1:18781/v1 as its model and http://127.0.0.1:18780 as its
SearXNG, and wait two seconds for an answer. A question with SLOW in it takes much longer.
"""

import asyncio
import json
import os
import re
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mcp.client.streamable_http import streamablehttp_client

from mcp import ClientSession

# The shared linter has a newer mcp than this image, with other names.
# pyright: reportAttributeAccessIssue=false

SITE = f"http://127.0.0.1:{os.environ.get('TOOLS_PORT', '8080')}"
SLOW = float(os.environ.get("TOOLS_SLOW_SECONDS", "9"))
failures = []
requests_seen = []
stream_options = []


def check(what: str, actual: object, expected: object = True):
    if actual != expected:
        failures.append(f"{what}: expected {expected!r}, got {actual!r}")


class Stand(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        page = {"url": "https://example.org/festival", "title": "Festival", "content": "The festival is on 14 March."}
        self.reply(json.dumps({"results": [page], "unresponsive_engines": []}).encode())

    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["content-length"])))
        requests_seen.append(asked["model"])
        searched = any(message["role"] == "tool" for message in asked["messages"])
        message, reason = {"role": "assistant", "content": "It is on 14 March [1]."}, "stop"
        if asked.get("tools") and not searched:
            if "SLOW" in json.dumps(asked["messages"]):
                time.sleep(SLOW)
            call = {"name": "web_search", "arguments": '{"query": "festival date"}'}
            message = {"role": "assistant", "tool_calls": [{"index": 0, "id": "c1", "type": "function", "function": call}]}
            reason = "tool_calls"
        base = {"id": "1", "created": 1, "model": asked["model"]}
        usage = {"prompt_tokens": 13, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 7}}
        if not asked.get("stream"):
            base["usage"] = usage
            choice = {"index": 0, "message": message, "finish_reason": reason}
            self.reply(json.dumps({**base, "object": "chat.completion", "choices": [choice]}).encode())
            return
        events = [
            json.dumps({**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": end}]})
            for delta, end in ((message, None), ({}, reason))
        ]
        include_usage = asked.get("stream_options", {}).get("include_usage")
        stream_options.append(include_usage)
        if include_usage:
            events.extend([json.dumps({**base, "choices": [], "usage": usage})] * 2)
        self.reply("".join(f"data: {event}\n\n" for event in [*events, "[DONE]"]).encode(), "text/event-stream")


async def call(tool, **arguments):
    """Each call opens its own session, because an assistant may reconnect while it waits."""
    async with streamablehttp_client(f"{SITE}/mcp") as (read, write, _), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool(tool, arguments)
        return result.isError, result.content[0].text


async def main():
    async with streamablehttp_client(f"{SITE}/mcp") as (read, write, _), ClientSession(read, write) as session:
        await session.initialize()
        check("the tools", sorted(tool.name for tool in (await session.list_tools()).tools), ["research", "research_result"])

    began = time.monotonic()
    error, text = await call("research", question="SLOW: when is the festival?")
    found = re.search(r'research_id "([\w-]+)"', text)
    check("a slow question returns an id", (error, bool(found)), (False, True))
    check("the id comes back in time", time.monotonic() - began < 5)
    research_id = found[1] if found else ""

    began = time.monotonic()
    await asyncio.to_thread(urllib.request.urlopen, f"{SITE}/ping", timeout=2)
    error, text = await call("research", question="When is the festival?")
    for _ in range(20):
        if "research_id" not in text:
            break
        error, text = await call("research_result", research_id=re.findall(r'"([\w-]+)"', text)[0])
    check("a second question is answered during the first", (error, time.monotonic() - began < SLOW), (False, True))
    check("the answer cites its source", "14 March" in text and "[1]" in text and "https://example.org/festival" in text)

    fast = json.loads(text.split("Usage receipt\n")[-1])
    check("two different runs", fast["run_id"] != research_id)
    text = "research_id"
    for _ in range(60):
        error, text = await call("research_result", research_id=research_id)
        if "research_id" not in text:
            break
    check("the slow answer arrives in a new session", (error, "https://example.org/festival" in text), (False, True))
    report = json.loads(text.split("Usage receipt\n")[-1])
    check("same question", report["run_id"], research_id)
    check("stream requests opt into usage", bool(stream_options) and all(stream_options))
    check("all requests reported", report["endpoint_coverage"], "complete")
    counts = report["models"]["stand-in"]
    check("every model request counted once", counts["calls"] + fast["totals"]["calls"], len(requests_seen))
    check("cached input counted once", counts["total"], 17 * counts["calls"])
    check("cache hits", counts["cache_read"], 7 * counts["calls"])
    check("a finished answer can be read again", await call("research_result", research_id=research_id), (False, text))
    check("an unknown id", (await call("research_result", research_id="nope"))[0])
    check("an empty question", (await call("research", question="  "))[0])

    many = await asyncio.gather(*(call("research", question=f"SLOW number {n}") for n in range(7)))
    check("only six questions are taken at once", sum(error for error, _ in many), 1)


for port in (18780, 18781):
    threading.Thread(target=ThreadingHTTPServer(("127.0.0.1", port), Stand).serve_forever, daemon=True).start()
asyncio.run(main())
print(json.dumps({"failures": failures}, indent=1) if failures else "tools: every check passed")
sys.exit(bool(failures))
