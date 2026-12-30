"""Two people use the built image through a proxy's sign-in, before and after a restart."""

import subprocess
from pathlib import Path


def test_accounts_follow_the_proxy_sign_in(image_ref, docker):
    script = Path(__file__).with_name("acceptance.py").resolve()
    app = docker.start(
        *docker.HARDENED,
        "--read-only",
        "--tmpfs", "/tmp:mode=1777",
        "--tmpfs", "/home/ldruser:uid=1000,gid=1000",
        "--mount", f"type=bind,src={script},dst=/acceptance.py,readonly",
        "-e", "LDR_SIGN_IN_SECRET=acceptance-only-not-a-deployment-secret",
        "-e", "TRUST_PROXY_HEADERS=true",
        image_ref,
    )
    wait = (
        "import time, urllib.request\n"
        "for _ in range(90):\n"
        "    try: urllib.request.urlopen('http://127.0.0.1:5000/api/v1/health', timeout=2); break\n"
        "    except OSError: time.sleep(1)\n"
        "else: raise SystemExit('the app did not become healthy')"
    )
    app.exec("python", "-c", wait)
    assert "every check passed" in app.exec("python", "/acceptance.py", "first")
    docker.host("docker", "restart", app.id)
    app.exec("python", "-c", wait)
    assert "every check passed" in app.exec("python", "/acceptance.py", "again")


def test_assistants_can_ask_and_collect_an_answer(image_ref, docker):
    script = Path(__file__).with_name("tools_acceptance.py").resolve()
    settings = {
        "RESEARCH_WAIT_SECONDS": "2",
        "LDR_LLM_PROVIDER": "openai_endpoint",
        "LDR_LLM_MODEL": "stand-in",
        "LDR_LLM_OPENAI_ENDPOINT_STREAM_USAGE": "true",
        "LDR_LLM_OPENAI_ENDPOINT_URL": "http://127.0.0.1:18781/v1",
        "LDR_LLM_OPENAI_ENDPOINT_API_KEY": "acceptance-only",
        "LDR_SEARCH_TOOL": "searxng",
        "LDR_SEARCH_ENGINE_WEB_SEARXNG_DEFAULT_PARAMS_INSTANCE_URL": "http://127.0.0.1:18780",
        "LDR_SEARCH_ENGINE_WEB_SEARXNG_DEFAULT_PARAMS_RESULT_FORMAT": "json",
    }
    tools = docker.start(
        *docker.HARDENED,
        "--read-only",
        "--tmpfs", "/tmp:mode=1777",
        "--tmpfs", "/home/ldruser:uid=1000,gid=1000",
        "--mount", f"type=bind,src={script},dst=/tools_acceptance.py,readonly",
        *(flag for name, value in settings.items() for flag in ("-e", f"{name}={value}")),
        "--entrypoint", "python",
        image_ref,
        "/opt/research-tools/research_tools.py",
    )
    wait = (
        "import time, urllib.request\n"
        "for _ in range(60):\n"
        "    try: urllib.request.urlopen('http://127.0.0.1:8080/ping', timeout=2); break\n"
        "    except OSError: time.sleep(1)\n"
        "else: raise SystemExit('the tool server did not start')"
    )
    tools.exec("python", "-c", wait)
    # A question starts a process that loads the app, which is slower on a CI runner than on a desktop.
    assert "every check passed" in tools.exec("env", "TOOLS_SLOW_SECONDS=30", "python", "/tools_acceptance.py")


def test_it_will_not_start_without_a_real_secret(image_ref):
    for secret in ([], ["-e", "LDR_SIGN_IN_SECRET=short"]):
        result = subprocess.run(["docker", "run", "--rm", *secret, image_ref], capture_output=True, text=True, check=False)
        assert result.returncode != 0
        assert "LDR_SIGN_IN_SECRET must be at least 32 characters" in result.stderr


def test_usage_receipts(image_ref, docker):
    script = Path(__file__).with_name("usage_acceptance.py")
    docker.run(*docker.HARDENED, "--network", "none", "--workdir", "/opt/research-tools",
               "--entrypoint", "python", image_ref, "-", input_text=script.read_text())
