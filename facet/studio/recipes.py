"""Saved Studio looks — plain Facet preset JSON files, usable from the CLI too."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import Preset
from ..pipeline import slugify

RECIPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


def recipe_id_for(name: str) -> str:
    return slugify(name)[:60].strip("-") or "look"


def list_recipes(directory: str | Path) -> list[dict[str, Any]]:
    directory = Path(directory)
    if not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.json"), key=lambda p: p.stem.lower()):
        if not RECIPE_ID_RE.fullmatch(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            preset = Preset.from_dict(data)
        except (OSError, ValueError, json.JSONDecodeError, TypeError):
            continue
        rows.append(
            {
                "id": path.stem,
                "name": preset.name or path.stem,
                "preset": preset.to_dict(),
            }
        )
    return rows


def save_recipe(directory: str | Path, name: str, preset_data: dict[str, Any]) -> dict[str, Any]:
    clean_name = " ".join(str(name).split())
    if not clean_name:
        raise ValueError("Look name cannot be blank")
    if len(clean_name) > 60:
        raise ValueError("Look name must be 60 characters or fewer")
    recipe_id = slugify(clean_name)[:60].strip("-")
    if not RECIPE_ID_RE.fullmatch(recipe_id):
        raise ValueError("Look name must contain at least one letter or number")

    data = dict(preset_data)
    data["name"] = clean_name
    preset = Preset.from_dict(data)

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{recipe_id}.json"
    overwritten = path.exists()
    preset.save(path)
    return {
        "id": recipe_id,
        "name": clean_name,
        "preset": preset.to_dict(),
        "overwritten": overwritten,
    }


def delete_recipe(directory: str | Path, recipe_id: str) -> bool:
    if not RECIPE_ID_RE.fullmatch(recipe_id or ""):
        raise ValueError("Invalid look id")
    directory = Path(directory).resolve()
    path = (directory / f"{recipe_id}.json").resolve()
    if path.parent != directory:
        raise ValueError("Invalid look id")
    if not path.is_file():
        return False
    path.unlink()
    return True
