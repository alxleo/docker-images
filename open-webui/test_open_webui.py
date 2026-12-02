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
