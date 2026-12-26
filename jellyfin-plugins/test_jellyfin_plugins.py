"""The plugins copy out under the restrictions a Jellyfin init container runs with."""


def test_plugins_copy_out_unprivileged(docker, image_ref):
    copied = docker.run(
        *docker.HARDENED,
        "--read-only",
        "--user",
        "1000:1000",
        "--tmpfs",
        "/out:uid=1000",
        image_ref,
        "sh",
        "-ec",
        "cp -R /plugins/. /out/ && cd /out && test -x tools/yt-dlp/yt-dlp && test -x tools/deno && find . -type f",
    ).split()
    missing = {
        "./sso/Jellyfin.Plugin.Sso.dll",
        "./chapter-segments/Jellyfin.Plugin.ChapterSegments.dll",
        "./theintrodb/TheIntroDB.dll",
        "./open-subtitles/Jellyfin.Plugin.OpenSubtitles.dll",
        "./vod/Jellyfin.Plugin.VOD.dll",
        "./plex-tv/Jellyfin.Plugin.PlexTV.dll",
    } - set(copied)
    assert not missing
    # Jellyfin writes meta.json itself; a packaged one turns automatic updates on.
    assert not [path for path in copied if path.endswith("meta.json")]
