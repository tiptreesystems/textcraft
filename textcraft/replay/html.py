"""Render replay data with the packaged, self-contained HTML viewer."""

import json
from importlib.resources import files


# The original embedded template had no final newline. Preserve generated output.
HTML_TEMPLATE = (
    files("textcraft.replay")
    .joinpath("templates/replay.html")
    .read_text(encoding="utf-8")
    .removesuffix("\n")
)


def generate_html(replay_data, output_path="replay.html"):
    """Generate the HTML replay file."""
    from textcraft.replay.sprites import build_sprite_manifest

    replay_json = json.dumps(replay_data, separators=(',', ':'))
    map_name = replay_data["map"]["name"]
    sprite_manifest_json = json.dumps(build_sprite_manifest(), separators=(',', ':'))

    html = HTML_TEMPLATE.replace("{{REPLAY_JSON}}", replay_json)
    html = html.replace("{{SPRITE_MANIFEST_JSON}}", sprite_manifest_json)
    html = html.replace("{{MAP_NAME}}", map_name)
    html = html.replace("{{MAP_NAME_UPPER}}", map_name.upper())

    with open(output_path, "w") as f:
        f.write(html)

    return output_path
