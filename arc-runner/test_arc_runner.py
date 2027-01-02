"""Acceptance tests for the disposable ARC runner image (run with IMAGE_REF set).

The pods run as UID 1001 with every capability dropped and no privilege
escalation, so every container here does too.
"""

import json
import re

import pytest


@pytest.fixture(scope="module")
def runner(docker, image_ref):
    container = docker.start(*docker.HARDENED, "--entrypoint", "sleep", image_ref, "infinity")
    yield container
    container.remove()


def test_kwok_control_plane_starts_offline(docker, image_ref):
    container = docker.start("--network", "none", *docker.HARDENED, "--entrypoint", "sleep", image_ref, "infinity")
    client = json.loads(container.exec("kubectl", "version", "--client", "-o", "json"))["clientVersion"]["gitVersion"]
    # The isolated container has no default route. Kubernetes rejects a loopback advertisement.
    container.exec(
        "env",
        f"KWOK_KUBE_VERSION={client}",
        "kwokctl",
        "create",
        "cluster",
        "--runtime=binary",
        "--components=etcd,kube-apiserver,kube-controller-manager",
        "--extra-args=kube-apiserver=advertise-address=192.0.2.1",
        "--kubeconfig=/tmp/kwok-test",
        "--timeout=90s",
        "--wait=30s",
    )
    assert container.exec("kubectl", "--kubeconfig=/tmp/kwok-test", "get", "--raw=/readyz").strip() == "ok"
    server = json.loads(container.exec("kubectl", "--kubeconfig=/tmp/kwok-test", "get", "--raw=/version"))
    assert server["gitVersion"] == client


def test_opengl_runtime_loads_offline(docker, image_ref):
    docker.run(
        "--network",
        "none",
        *docker.HARDENED,
        "--entrypoint",
        "python",
        image_ref,
        "-c",
        "import ctypes; ctypes.CDLL('libGL.so.1')",
    )


def test_browser_previews_render_offline(docker, image_ref):
    script = r"""
import struct
import subprocess

from playwright.sync_api import sync_playwright

markdown = "### ✅ Ready\n\n<details><summary>More</summary>\n\n[Job](https://example.org)\n\n</details>"
html = subprocess.check_output(["cmark-gfm", "--unsafe", "--extension", "tagfilter"], input=markdown, text=True)
assert subprocess.check_output(["fc-match", "-f", "%{family}", "Noto Color Emoji"], text=True) == "Noto Color Emoji"
with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    for width in (1180, 390):
        page = browser.new_page(viewport={"width": width, "height": 844}, java_script_enabled=False, offline=True)
        page.set_content(html)
        assert page.get_by_role("heading").inner_text() == "✅ Ready"
        assert page.locator("details").count() == 1
        assert page.get_by_text("Job", exact=True).get_attribute("href") == "https://example.org"
        png = page.screenshot(full_page=True)
        assert png.startswith(b"\x89PNG\r\n\x1a\n")
        assert struct.unpack_from(">I", png, 16)[0] == width
        page.close()
    browser.close()
"""
    docker.run(
        "--network",
        "none",
        *docker.HARDENED,
        "-e",
        "PLAYWRIGHT_BROWSERS_PATH=0",
        "--entrypoint",
        "/opt/playwright/bin/python",
        image_ref,
        "-c",
        script,
    )


def test_runner_user_and_home(runner):
    runner.bash(
        'test "$(id -u)" = 1001; test "$(id -g)" = 1001; test "$HOME" = /home/runner; '
        'test -w "$HOME"; test ! -e /home/runner/k8s'
    )


def test_released_runner_and_its_node(runner):
    assert re.fullmatch(r"\d+\.\d+\.\d+", runner.exec("/home/runner/bin/Runner.Listener", "--version").strip())
    assert runner.exec("/home/runner/externals/node24/bin/node", "-e", "console.log(1 + 1)").strip() == "2"


@pytest.mark.parametrize(
    "command",
    [
        "git --version",
        "kwokctl --version",
        "uv --version",
        "jq --version",
        "python --version",
        "zsh --version",
        "bats --version",
        "chezmoi --version",
    ],
)
def test_inherited_tool_starts(runner, command):
    runner.exec(*command.split())


def test_zsh_at_both_paths_and_bats_runs_it(runner):
    runner.bash("test -x /bin/zsh; test -x /usr/bin/zsh")
    runner.bash("""printf '%s\\n' '@test "bats-ok" { run zsh -c "print -r zsh-ok"; [ "$output" = zsh-ok ]; }' > /tmp/ci.bats""")
    assert "ok 1 bats-ok" in runner.exec("bats", "/tmp/ci.bats")


def test_inherited_tool_tree_is_complete(runner):
    assert runner.exec("flux-schema", "version").strip() == runner.exec("mise", "current", "github:fluxcd/flux-schema").strip()
    assert runner.exec("mise", "ls", "--missing").strip() == ""


def test_project_mise_pins_install_beside_baseline(docker, image_ref, repo_root):
    script = (repo_root / "arc-runner" / "test-project-mise.sh").read_text()
    docker.run(*docker.HARDENED, "--entrypoint", "bash", image_ref, "-euo", "pipefail", input_text=script)
