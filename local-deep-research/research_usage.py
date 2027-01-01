"""Observe the OpenAI-compatible endpoint in one research child, including SDK retries."""

import json
import re
from itertools import count
from threading import Lock

from openai._streaming import SSEDecoder


def number(*values):
    return next((value for value in values if type(value) is int and 0 <= value < 2**63), None)


def tokens(usage):
    # Chat Completions prompt tokens already include cache hits and writes.
    details = usage.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    read = number(details.get("cached_tokens"), usage.get("cache_read_input_tokens"))
    write = number(
        details.get("cache_write_tokens"),
        details.get("cache_creation_tokens"),
        usage.get("cache_creation_input_tokens"),
    )
    incoming = number(usage.get("prompt_tokens"))
    outgoing = number(usage.get("completion_tokens"))
    return {"input": incoming, "output": outgoing, "cache_read": read, "cache_write": write}


def decode(data):
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


class Observer:
    """Only numeric snapshots and the requested model cross the pipe before the final answer."""

    def __init__(self, out):
        self.out = out
        self.ids = count()
        self.lock = Lock()

    def emit(self, **event):
        with self.lock:
            self.out.write(json.dumps(event) + "\n")
            self.out.flush()

    def request(self, request):
        if request.method != "POST" or not request.url.path.endswith("/chat/completions"):
            return
        model = decode(request.content).get("model")
        if not isinstance(model, str) or not re.fullmatch(r"[\w./:@-]{1,128}", model):
            model = "unknown"
        attempt = next(self.ids)
        request.extensions["research_attempt"] = attempt
        self.emit(attempt=attempt, model=model)

    def observe(self, response):
        attempt = response.request.extensions.get("research_attempt")
        if attempt is None:
            return None

        def record(data):
            usage = decode(data).get("usage")
            if isinstance(usage, dict) and usage:
                self.emit(attempt=attempt, usage=tokens(usage))

        if "text/event-stream" not in response.headers.get("content-type", "").lower():
            buffer = bytearray()

            def feed_json(chunk):
                if chunk is not None:
                    buffer.extend(chunk)
                    return
                record(buffer)
                buffer.clear()
                self.emit(attempt=attempt, finished=response.is_success)

            return feed_json

        # The SDK may stop reading as soon as it sees [DONE]. Dispatch CR
        # immediately and consume a following LF even across chunk boundaries.
        events = SSEDecoder()
        pending = bytearray()
        after_cr = False

        def feed_stream(chunk):
            nonlocal after_cr
            if not chunk:
                return
            if after_cr:
                chunk = chunk.removeprefix(b"\n")
            after_cr = chunk.endswith(b"\r")
            *lines, tail = re.split(rb"\r\n?|\n", chunk)
            for line in lines:
                pending.extend(line)
                event = events.decode(pending.decode("utf-8-sig", errors="replace"))
                pending.clear()
                if event is None:
                    continue
                if event.data == "[DONE]":
                    self.emit(attempt=attempt, finished=response.is_success)
                    return
                record(event.data)
            pending.extend(tail)

        return feed_stream

    def response(self, response):
        feed = self.observe(response)
        if feed is None:
            return
        original = response.iter_bytes

        def read(*args, **kwargs):
            for chunk in original(*args, **kwargs):
                feed(chunk)
                yield chunk
            feed(None)

        response.iter_bytes = read

    async def async_request(self, request):
        self.request(request)

    async def async_response(self, response):
        feed = self.observe(response)
        if feed is None:
            return
        original = response.aiter_bytes

        async def read(*args, **kwargs):
            async for chunk in original(*args, **kwargs):
                feed(chunk)
                yield chunk
            feed(None)

        response.aiter_bytes = read

    def install(self):
        # LDR owns client caching, socket policy, guards, timeouts and retries. Attach
        # once at construction, before the pair is shared across research threads.
        from local_deep_research.llm.providers import _helpers

        build = _helpers._build_no_redirect_openai_clients

        def clients(*args, **kwargs):
            sync, asynchronous = build(*args, **kwargs)
            sync.event_hooks["request"].append(self.request)
            sync.event_hooks["response"].append(self.response)
            asynchronous.event_hooks["request"].append(self.async_request)
            asynchronous.event_hooks["response"].append(self.async_response)
            return sync, asynchronous

        _helpers._build_no_redirect_openai_clients = clients


def summary(calls):
    result = {"calls": len(calls) or None, "failed_or_unfinished": sum(not call.get("finished") for call in calls)}
    for field in ("input", "output", "cache_read", "cache_write", "total"):
        values = [call["usage"][field] for call in calls if call.get("usage", {}).get(field) is not None]
        result[field] = sum(values) if values else None
        result[field + "_calls"] = len(values)
    return result


def receipt(data, run_id, elapsed, success):
    attempts = {}
    answer = ""
    for line in data.splitlines():
        event = decode(line)
        if "answer" in event:
            answer = event["answer"].strip()
        elif "attempt" in event:
            # Usage frames are cumulative snapshots, never additional calls.
            attempt = attempts.setdefault(event["attempt"], {})
            if "usage" in event:
                readings = attempt.setdefault("usage", {})
                readings.update({name: value for name, value in event["usage"].items() if value is not None})
                if "input" in readings and "output" in readings:
                    readings["total"] = readings["input"] + readings["output"]
            else:
                attempt.update(event)
    calls = list(attempts.values())
    totals = summary(calls)
    coverage = "unknown"
    if totals["input_calls"] or totals["output_calls"] or totals["cache_read_calls"] or totals["cache_write_calls"]:
        coverage = "partial"
        if success and answer and not totals["failed_or_unfinished"] and totals["total_calls"] == len(calls):
            coverage = "complete"
    models = sorted({call["model"] for call in calls})
    report = {
        "run_id": run_id,
        "elapsed_ms": round(elapsed * 1000),
        "scope": "OpenAI chat HTTP attempts by requested model. Reported tokens include cache in input. Total covers paired input and output.",
        "endpoint_coverage": coverage,
        "provider_coverage": "unknown",
        "limits": "Gateway retries unseen. Endpoint may synthesize usage.",
        "totals": totals,
        "models": {model: summary([call for call in calls if call["model"] == model]) for model in models},
    }
    return answer, "\n\nUsage receipt\n" + json.dumps(report, separators=(",", ":"))
