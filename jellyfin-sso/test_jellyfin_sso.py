"""The plugin copies out under the restrictions a Jellyfin init container runs with."""


def test_plugin_copies_out_unprivileged(docker, image_ref):
    copied = docker.run(
        *docker.HARDENED,
        "--read-only",
        "--user",
        "1000:1000",
        "--tmpfs",
        "/config:uid=1000",
        image_ref,
        "sh",
        "-ec",
        "cp -R /plugin /config/sso && ls /config/sso",
    ).split()
    assert "Jellyfin.Plugin.Sso.dll" in copied
    # Jellyfin writes meta.json itself; a packaged one could turn automatic updates on.
    assert "meta.json" not in copied
