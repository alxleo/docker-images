"""Let AI assistants ask Local Deep Research a question, as two MCP tools over HTTP.

Upstream's own tool server speaks only stdio and handles one call at a time. Assistants
give up on a call after about a minute, and research takes longer, so a long question
returns an id that a later call can collect.

It has no accounts and saves nothing, so it cannot reach anyone's reports. Answers live
in memory until they expire or the server restarts. Only a gateway that signs its
callers in may reach the port, because every question costs model use.
"""

import asyncio
import os
import secrets
import sys
import time
from dataclasses import dataclass, field

from mcp.server.fastmcp import FastMCP  # pyright: ignore[reportAttributeAccessIssue]  # the shared linter has a newer mcp
from mcp.server.fastmcp.exceptions import ToolError
from research_usage import Observer, receipt
from starlette.responses import PlainTextResponse

WAIT = float(os.environ.get("RESEARCH_WAIT_SECONDS", "45"))
RUNNING = int(os.environ.get("RESEARCH_MAX_RUNNING", "2"))
WAITING = 4
LIMIT = 30 * 60
KEEP = 24 * 3600
FAILED = "The research failed. Try again in a few minutes, or ask a narrower question."


@dataclass
class Job:
    task: asyncio.Task
    started: float = field(default_factory=time.monotonic)


jobs: dict[str, Job] = {}
slots = asyncio.Semaphore(RUNNING)
server = FastMCP("deep-research", host="0.0.0.0", port=8080, stateless_http=True, log_level="WARNING")


async def run(question, research_id):
    """Answer in a process of its own: upstream researches on a main thread only, and a stuck run can be stopped."""
    started = time.monotonic()
    text = question.encode(errors="replace")
    async with slots:
        child = await asyncio.create_subprocess_exec(
            sys.executable, __file__, "answer", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        communication = asyncio.create_task(child.communicate(text))
        try:
            done, _ = await asyncio.wait({communication}, timeout=LIMIT)
        finally:
            # Whatever went wrong, no research runs on without a slot.
            if child.returncode is None:
                child.kill()
                await child.wait()
        data, _ = await communication
    answer, usage = receipt(data, research_id, time.monotonic() - started, bool(done) and child.returncode == 0)
    if not done:
        raise ToolError(f"The research was stopped after {LIMIT // 60} minutes. Ask a narrower question." + usage)
    # The reason can quote a provider's reply, so it stays in the log.
    if child.returncode or not answer:
        raise ToolError(FAILED + usage)
    return answer + usage


async def collect(research_id):
    job = jobs[research_id]
    await asyncio.wait({job.task}, timeout=WAIT)
    if job.task.done():
        return job.task.result()
    return (
        f"Still researching after {(time.monotonic() - job.started) / 60:.0f} min. Most questions take 1 to 5 minutes. "
        f'Call research_result with research_id "{research_id}" to wait for the answer.'
    )


@server.tool()
async def research(question: str) -> str:
    """Research a question on the web and in academic sources, and get a cited answer.

    Use it for questions that need several sources compared, not for a quick lookup. Ask
    one complete question, with any context it needs. It takes 1 to 5 minutes: if the
    answer is not ready within a minute, you get a research_id for research_result.
    Finished answers end with a JSON usage receipt for the observed model requests.
    """
    question = question.strip()
    if not 3 <= len(question) <= 10_000:
        raise ToolError("Ask a question of 3 to 10,000 characters.")
    if sum(not job.task.done() for job in jobs.values()) >= RUNNING + WAITING:
        raise ToolError("Too many questions are being researched. Try again in a few minutes.")
    research_id = secrets.token_urlsafe(12)
    task = asyncio.create_task(run(question, research_id))
    task.add_done_callback(lambda _: asyncio.get_running_loop().call_later(KEEP, jobs.pop, research_id, None))
    jobs[research_id] = Job(task)
    return await collect(research_id)


@server.tool()
async def research_result(research_id: str) -> str:
    """Wait for an answer that research has not finished yet. Call it again if it is still running."""
    if research_id not in jobs:
        raise ToolError("No research has this id. It expired or the server restarted, so ask the question again.")
    return await collect(research_id)


@server.custom_route("/ping", methods=["GET"])
async def ping(_request):
    return PlainTextResponse("ok")


def answer():
    """Read a question from stdin and write its cited answer to stdout."""
    # Libraries may print, so only the answer gets the real stdout.
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)
    # Some compatible endpoints reject stream_options. Keep an explicit opt-out.
    os.environ.setdefault("LDR_LLM_OPENAI_ENDPOINT_STREAM_USAGE", "true")
    # The journal check downloads a few hundred MB in the background, which would start again with every question.
    for engine in ("ARXIV", "NASA_ADS", "OPENALEX", "SEMANTIC_SCHOLAR"):
        os.environ[f"LDR_SEARCH_ENGINE_WEB_{engine}_JOURNAL_REPUTATION_ENABLED"] = "false"
    from local_deep_research.api import quick_summary
    from local_deep_research.api.settings_utils import create_settings_snapshot
    from local_deep_research.security.log_sanitizer import redact_log_record
    from local_deep_research.security.process_dump_policy import enforce_process_dump_policy
    from loguru import logger

    # Upstream's own start-up steps: no credentials in the log, and none readable from /proc. The logging ones are
    # copied from its configure_mcp_logging, because importing that needs upstream's newer mcp.
    logger.enable("local_deep_research")
    logger.configure(
        handlers=[{"sink": sys.stderr, "level": "INFO", "diagnose": False, "enqueue": True}], patcher=redact_log_record
    )
    enforce_process_dump_policy()
    code = 0
    try:
        observer = Observer(out)
        observer.install()
        result = quick_summary(sys.stdin.read(), settings_snapshot=create_settings_snapshot())
        if result.get("error"):
            raise RuntimeError(result["error"])
        observer.emit(answer=result["formatted_findings"])
    except Exception:  # noqa: BLE001 -- any failure must reach the log and the exit code
        logger.exception("Research failed")
        code = 1
    logger.remove()
    # Upstream leaves worker threads behind that would keep this process alive.
    os._exit(code)


if __name__ == "__main__":
    if sys.argv[1:] == ["answer"]:
        answer()
    server.run(transport="streamable-http")
