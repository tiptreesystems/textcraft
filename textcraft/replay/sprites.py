"""Load replay sprite files from disk for embedding in generated HTML."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_SPRITE_ROOT = Path(__file__).resolve().parent / "sprites"


def _data_uri(path: Path) -> str:
    data = path.read_bytes()
    mime, _ = mimetypes.guess_type(str(path))
    if not mime:
        suffix = path.suffix.lower()
        if suffix == ".svg":
            mime = "image/svg+xml"
        elif suffix == ".png":
            mime = "image/png"
        elif suffix == ".webp":
            mime = "image/webp"
        else:
            mime = "application/octet-stream"
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _file_key(stem: str) -> str:
    """Map filename stem to game id (command-center -> command_center)."""
    return stem.replace("-", "_")


def build_sprite_manifest(sprite_root: Optional[Path] = None) -> Dict[str, Any]:
    """
    Scan the replay sprites folder and return data URIs for the HTML viewer.

    Expected layout::

        sprites/
          resource.png
          death.png
          units/soldier.png, worker.png, ...
          buildings/command-center.png, extractor.png, ...
    """
    root = sprite_root or DEFAULT_SPRITE_ROOT
    manifest: Dict[str, Any] = {
        "units": {},
        "structures": {},
        "resource": None,
        "death": None,
    }

    if not root.is_dir():
        return manifest

    units_dir = root / "units"
    if units_dir.is_dir():
        for path in sorted(units_dir.glob("*.png")):
            manifest["units"][_file_key(path.stem)] = _data_uri(path)

    buildings_dir = root / "buildings"
    if buildings_dir.is_dir():
        for path in sorted(buildings_dir.glob("*.png")):
            manifest["structures"][_file_key(path.stem)] = _data_uri(path)

    resource_path = root / "resource.png"
    if resource_path.is_file():
        manifest["resource"] = _data_uri(resource_path)

    death_path = root / "death.png"
    if death_path.is_file():
        manifest["death"] = _data_uri(death_path)

    return manifest
