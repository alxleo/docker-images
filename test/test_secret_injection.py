"""
Docker secret injection integration tests with live containers.

Uses the Karakeep MCP image to validate that the entrypoint loads Docker
secrets into environment variables.

Requires Docker. CI runs these in the mcp-smoke-test job.
"""

import os
import subprocess

import pytest

MCP_IMAGE = os.environ.get("TEST_MCP_IMAGE", "test-mcp-karakeep:latest")
BASE_PORT = 18090


def _build_canary_image():
    """Build the Karakeep image if not already available."""
    result = subprocess.run(
        ["docker", "image", "inspect", MCP_IMAGE],
        capture_output=True,
        check=False,
    )
    if result.returncode == 0:
        return  # Already built

    repo_root = subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"], text=True
    ).strip()
    result = subprocess.run(
        [
            "docker", "build",
            "-f", f"{repo_root}/mcp/Dockerfile.npm",
            "--build-arg", "MCP_PACKAGE=@karakeep/mcp@0.36.1",
            "-t", MCP_IMAGE,
            f"{repo_root}/mcp",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Build failed: {result.stderr}"


@pytest.fixture(scope="module", autouse=True)
def _ensure_image():
    """Build the MCP canary image once per test module."""
    _build_canary_image()


class TestSecretInjection:
    """Validate entrypoint.py injects /run/secrets/* into environment.

    `docker exec env` spawns a new process with Docker's original env,
    NOT PID 1's modified env. The entrypoint sets vars via os.environ
    then execvp, so only PID 1 has them. We read /proc/1/environ instead.
    """

    @staticmethod
    def _pid1_env(container_name: str) -> str:
        """Read PID 1's environment from /proc/1/environ (null-separated)."""
        result = subprocess.run(
            [
                "docker", "exec", container_name,
                "sh", "-c", "tr '\\0' '\\n' < /proc/1/environ",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"Failed to read PID 1 env: {result.stderr}"
        return result.stdout

    def test_docker_secret_env_injection(self, run_container, tmp_path):
        """Secret file content becomes an environment variable in PID 1."""
        secret_file = tmp_path / "brave_api_key"
        secret_file.write_text("test-secret-value")

        port = BASE_PORT
        run_container(
            MCP_IMAGE,
            "test-secret-inject",
            env={"MCP_STARTUP_JITTER": "0"},
            ports={str(port): "8080"},
            volumes=[f"{secret_file}:/run/secrets/brave_api_key:ro"],
            health_url=f"http://localhost:{port}/ping",
            timeout=30,
        )
        env_output = self._pid1_env("test-secret-inject")
        assert "BRAVE_API_KEY=test-secret-value" in env_output

    def test_docker_secret_uppercase(self, run_container, tmp_path):
        """Secret filenames are uppercased in PID 1's environment."""
        secret_file = tmp_path / "my_token"
        secret_file.write_text("token-123")

        port = BASE_PORT + 1
        run_container(
            MCP_IMAGE,
            "test-secret-upper",
            env={"MCP_STARTUP_JITTER": "0"},
            ports={str(port): "8080"},
            volumes=[f"{secret_file}:/run/secrets/my_token:ro"],
            health_url=f"http://localhost:{port}/ping",
            timeout=30,
        )
        env_output = self._pid1_env("test-secret-upper")
        assert "MY_TOKEN=token-123" in env_output
