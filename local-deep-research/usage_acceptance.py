"""Exercise the image's SDK and tool functions without network access."""

import asyncio
import io
import json
from unittest.mock import AsyncMock, patch

import httpx2
import research_tools as tools
from openai import OpenAI
from research_usage import Observer, receipt

out = io.StringIO()
observer = Observer(out)
answer = "The answer [1].\n[1] https://example.org/"
attempts = []


def endpoint(request):
    attempts.append(request.url.path)
    if len(attempts) == 1:
        return httpx2.Response(429, headers={"retry-after-ms": "1"}, json={"error": "private"})
    body = {"choices": [], "usage": {"prompt_tokens": 8, "completion_tokens": 0, "cache_creation_input_tokens": 5}}
    return httpx2.Response(
        200, headers={"content-type": "application/json"}, stream=httpx2.ByteStream(json.dumps(body).encode())
    )


def report(text):
    content, raw = text.split("\n\nUsage receipt\n")
    assert content == answer
    assert "private" not in raw
    return json.loads(raw)


def check_stream(body, expected_total, coverage, unfinished):
    for size in (1, 7, len(body)):
        pipe = io.StringIO()
        watcher = Observer(pipe)
        request = httpx2.Request("POST", "https://example.org/chat/completions", json={"model": "stream"})
        watcher.request(request)
        response = httpx2.Response(
            200, request=request, headers={"content-type": "text/event-stream"}, stream=httpx2.ByteStream(body)
        )
        watcher.response(response)
        chunks = response.iter_bytes(chunk_size=size)
        # The SDK can stop after [DONE] without requesting another chunk.
        assert b"".join(next(chunks) for _ in range(0, len(body), size)) == body
        watcher.emit(answer=answer)
        content, footer = receipt(pipe.getvalue().encode(), "run", 1, True)
        result = report(content + footer)
        assert result["endpoint_coverage"] == coverage
        assert result["totals"]["failed_or_unfinished"] == unfinished
        assert result["totals"]["total"] == expected_total


async def main():
    frame = b'data: {"usage":{"prompt_tokens":13,"completion_tokens":4}}\n\n'
    done = b"data: [DONE]\n\n"
    for newline in (b"\n", b"\r", b"\r\n"):
        multiline = frame.replace(b",", b",\ndata: ")
        for event in (frame, multiline):
            body = (b": \xe2\x98\x83\n" + event + done).replace(b"\n", newline)
            check_stream(body, 17, "complete", 0)
    check_stream(frame + done[:-1], 17, "partial", 1)
    check_stream(frame[:-1], None, "unknown", 1)
    check_stream(b'data: {"usage":null}\n\n' + done, None, "unknown", 0)
    check_stream(b'data: {"usage":{"prompt_tokens":0,"completion_tokens":0}}\n\n' + done, 0, "complete", 0)

    with httpx2.Client(
        transport=httpx2.MockTransport(endpoint),
        event_hooks={"request": [observer.request], "response": [observer.response]},
    ) as client:
        sdk = OpenAI(api_key="synthetic", base_url="https://example.org/v1", http_client=client, max_retries=1)
        sdk.chat.completions.create(model="first", messages=[{"role": "user", "content": "private"}])
    assert attempts == ["/v1/chat/completions"] * 2

    # Two interleaved streams, one interrupted before the terminal event.
    streams = []
    for model in ("second", "first"):
        request = httpx2.Request("POST", "https://example.org/chat/completions", json={"model": model})
        await observer.async_request(request)
        body = b'data: {"usage":{"prompt_tokens":3}}\r\n\r\n'
        if model == "first":
            frame = b'data: {"usage":{"prompt_tokens":9,"completion_tokens":2,"prompt_tokens_details":{"cached_tokens":4}}}\n\n'
            body = frame * 2 + b"data: [DONE]\n\n"
        response = httpx2.Response(
            200, request=request, headers={"content-type": "text/event-stream"}, stream=httpx2.ByteStream(body)
        )
        await observer.async_response(response)
        streams.append(response.aiter_bytes(chunk_size=8))
    assert await anext(streams[1]) == b'data: {"'
    assert b"".join([chunk async for chunk in streams[0]]) == b'data: {"usage":{"prompt_tokens":3}}\r\n\r\n'
    assert b"".join([chunk async for chunk in streams[1]]) == body[8:]
    observer.emit(answer=answer)
    data = out.getvalue().encode()
    assert b"private" not in data
    child = AsyncMock(returncode=0)
    child.communicate.return_value = (data, None)
    with patch.object(asyncio, "create_subprocess_exec", return_value=child):
        direct = await tools.research("private")
        result = report(direct)
        assert await tools.research_result(result["run_id"]) == direct
        child.communicate.assert_awaited_once()
    assert result["endpoint_coverage"] == "partial"
    assert result["models"]["second"]["output"] is None
    assert result["models"]["first"]["calls"] == 3
    assert result["totals"] == {
        "calls": 4,
        "failed_or_unfinished": 2,
        "input": 20,
        "input_calls": 3,
        "output": 2,
        "output_calls": 2,
        "cache_read": 4,
        "cache_read_calls": 1,
        "cache_write": 5,
        "cache_write_calls": 1,
        "total": 19,
        "total_calls": 2,
    }

    # A child killed mid-request leaves a complete start record and a truncated event.
    async def stalled(_text):
        await killed.wait()
        return b'{"attempt":0,"model":"first"}\n{"attempt":', None

    killed = asyncio.Event()
    child = AsyncMock(returncode=None)
    child.communicate = stalled
    child.kill = killed.set
    with patch.object(asyncio, "create_subprocess_exec", return_value=child), patch.object(tools, "LIMIT", 0):
        try:
            await tools.research("private")
        except tools.ToolError as exc:
            message, raw = str(exc).split("\n\nUsage receipt\n")
            assert "stopped" in message and json.loads(raw)["totals"]["failed_or_unfinished"] == 1
        else:
            raise AssertionError("the deadline must stop the child")

    for raw, calls in ((b"", None), (b'{"attempt":0,"model":"first"}\n', 1)):
        empty = report(answer + receipt(raw, "id", 1, False)[1])
        assert empty["endpoint_coverage"] == "unknown"
        assert empty["totals"]["calls"] == calls and empty["totals"]["total"] is None


asyncio.run(main())
