"""Test the actual Open WebUI image using isolated data and fixture providers."""

from pathlib import Path


def test_connection_catalog_and_private_presets(docker, image_ref):
    script = Path(__file__).with_name("catalog_contract.py").read_text()
    output = docker.run(
        *docker.HARDENED,
        "--network",
        "none",
        "--env",
        "DATA_DIR=/tmp/open-webui-test",
        "--entrypoint",
        "python",
        image_ref,
        "-",
        input_text=script,
    )
    assert "Connection discovery and private preset authorization passed" in output


def test_default_entrypoint_can_start_as_non_root(docker, image_ref):
    server = docker.start(
        *docker.HARDENED,
        "--network",
        "none",
        "--env",
        "ENABLE_OLLAMA_API=false",
        "--env",
        "OFFLINE_MODE=true",
        "--env",
        "RAG_EMBEDDING_ENGINE=openai",
        image_ref,
    )
    status = server.exec_result(
        "bash",
        "-euc",
        'test "$(id -u)" = 1000\n'
        "for attempt in {1..40}; do\n"
        "    if curl -fsS --max-time 1 http://127.0.0.1:8080/health; then\n"
        '        test -s "$WEBUI_SECRET_KEY_FILE"\n'
        "        exit $?\n"
        "    fi\n"
        "    sleep 1\n"
        "done\n"
        "exit 1",
    )
    assert status.returncode == 0, docker.host("docker", "logs", "--tail", "25", server.id)
