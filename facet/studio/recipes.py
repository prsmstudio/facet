"""Saved Studio looks — plain Facet preset JSON files, usable from the CLI too."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..config import Preset
from ..pipeline import slugify
from .models import CardLookModel

RECIPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")
CARD_RECIPE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}$")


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


# ---------------------------------------------------------------------------
# Saved logo-card looks (recipes/cards/<id>.json)
# ---------------------------------------------------------------------------


def _card_recipes_dir(directory: str | Path) -> Path:
    return Path(directory) / "cards"


def _card_recipe_id(name: str) -> str:
    clean_name = " ".join(str(name).split())
    if not clean_name:
        raise ValueError("Card look name cannot be blank")
    if len(clean_name) > 60:
        raise ValueError("Card look name must be 60 characters or fewer")
    recipe_id = slugify(clean_name)[:60].strip("-")
    if not CARD_RECIPE_ID_RE.fullmatch(recipe_id):
        raise ValueError("Card look name must contain at least one letter or number")
    return recipe_id


def list_card_recipes(directory: str | Path) -> list[dict[str, Any]]:
    cards_dir = _card_recipes_dir(directory)
    if not cards_dir.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(cards_dir.glob("*.json"), key=lambda p: p.stem.lower()):
        if not CARD_RECIPE_ID_RE.fullmatch(path.stem):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            look = CardLookModel.model_validate(data.get("look"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        rows.append(
            {
                "id": path.stem,
                "name": str(data.get("name") or path.stem),
                "look": look.model_dump(),
                "bg_spec": look.to_look().bg_spec,
            }
        )
    return rows


def save_card_recipe(directory: str | Path, name: str, look_data: dict[str, Any]) -> dict[str, Any]:
    clean_name = " ".join(str(name).split())
    recipe_id = _card_recipe_id(clean_name)
    look = CardLookModel.model_validate(look_data)
    cards_dir = _card_recipes_dir(directory)
    cards_dir.mkdir(parents=True, exist_ok=True)
    path = cards_dir / f"{recipe_id}.json"
    overwritten = path.exists()
    payload = {"name": clean_name, "look": look.model_dump()}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return {
        "id": recipe_id,
        "name": clean_name,
        "look": look.model_dump(),
        "bg_spec": look.to_look().bg_spec,
        "overwritten": overwritten,
    }


def delete_card_recipe(directory: str | Path, recipe_id: str) -> bool:
    if not CARD_RECIPE_ID_RE.fullmatch(recipe_id or ""):
        raise ValueError("Invalid card look id")
    cards_dir = _card_recipes_dir(directory).resolve()
    path = (cards_dir / f"{recipe_id}.json").resolve()
    if path.parent != cards_dir:
        raise ValueError("Invalid card look id")
    if not path.is_file():
        return False
    path.unlink()
    return True
