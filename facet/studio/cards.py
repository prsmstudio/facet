"""Local logo library and upload store for the Studio logo-card editor.

The library scans the sibling ``prism-wallpapers`` collections tree (or the
configured ``FACET_COLLECTIONS_DIR`` / ``StudioSettings.collections_dir``) for
brand logos under ``networks/`` and ``companies/``.  Uploaded logos live in
memory only for the lifetime of the local Studio process.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from ..cards import legacy_hotfix_for
from ..catalog import humanize_slug
from ..paths import project_root

LOGO_CATEGORIES: list[tuple[str, str]] = [("networks", "Networks"), ("companies", "Companies")]
VARIANTS: list[tuple[str, str]] = [("color", "Color"), ("white", "White")]
MAX_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_UPLOAD_DIMENSION = 12000
DATA_URL_RE = re.compile(r"^data:image/[a-zA-Z0-9.+-]+;base64,(.*)$", re.DOTALL)
LEADING_ID_RE = re.compile(r"^(\d+)-(.+)$")
TRAILING_NUMBER_RE = re.compile(r"_(\d+)$")


def _natural_key(value: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", value)]


def _brand_name(folder_name: str) -> tuple[int | None, str]:
    match = LEADING_ID_RE.match(folder_name)
    if match:
        return int(match.group(1)), humanize_slug(match.group(2))
    return None, humanize_slug(folder_name)


def _logo_label(variant: str, stem: str) -> str:
    label = variant.capitalize()
    match = TRAILING_NUMBER_RE.search(stem)
    if match:
        label = f"{label} {int(match.group(1))}"
    return label


class CardLibrary:
    """Read-only view of brand logos found in the collections tree."""

    def __init__(self, collections_dir: str | Path) -> None:
        configured = Path(collections_dir).expanduser()
        self.root = self._resolve_root(configured)
        self.available = self.root.is_dir()

    @staticmethod
    def _resolve_root(configured: Path) -> Path:
        if configured.is_dir():
            return configured.resolve()
        sibling = project_root().parent / "prism-wallpapers" / "collections"
        try:
            if sibling.is_dir():
                return sibling.resolve()
        except OSError:
            pass
        return configured.resolve()

    def brands(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        rows: list[dict[str, Any]] = []
        for category, category_label in LOGO_CATEGORIES:
            cat_dir = self.root / category
            if not cat_dir.is_dir():
                continue
            for brand_dir in sorted(cat_dir.iterdir(), key=lambda p: p.name.lower()):
                if not brand_dir.is_dir():
                    continue
                tmdb_id, name = _brand_name(brand_dir.name)
                logos: list[dict[str, Any]] = []
                for variant, variant_label in VARIANTS:
                    logo_dir = brand_dir / "logos" / variant
                    if not logo_dir.is_dir():
                        continue
                    files = sorted(
                        (p for p in logo_dir.iterdir() if p.is_file() and p.suffix.lower() == ".png"),
                        key=lambda p: _natural_key(p.name),
                    )
                    for file in files:
                        stem = file.stem
                        ref = f"{category}/{brand_dir.name}/logos/{variant}/{file.name}"
                        logos.append(
                            {
                                "ref": ref,
                                "variant": variant,
                                "variant_label": variant_label,
                                "file": file.name,
                                "stem": stem,
                                "label": _logo_label(variant, stem),
                                "hotfix": legacy_hotfix_for(stem),
                            }
                        )
                if not logos:
                    continue
                rows.append(
                    {
                        "id": f"{category}/{brand_dir.name}",
                        "category": category,
                        "category_label": category_label,
                        "name": name,
                        "slug": brand_dir.name,
                        "tmdb_id": tmdb_id,
                        "logos": logos,
                    }
                )
        rows.sort(key=lambda row: (row["category"] != "networks", row["name"].lower()))
        return rows

    def library_root(self) -> Path:
        return self.root

    def resolve_ref(self, ref: str) -> Path | None:
        """Resolve a library ref to a real PNG inside the collections tree."""
        text = str(ref or "").strip().replace("\\", "/")
        if not text or text.startswith("/"):
            return None
        parts = text.split("/")
        if len(parts) != 5 or parts[0] not in ("networks", "companies"):
            return None
        if parts[2] != "logos" or parts[3] not in ("color", "white"):
            return None
        if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
            return None
        try:
            root = self.root.resolve()
            candidate = (root / Path(*parts)).resolve()
            candidate.relative_to(root)
        except (OSError, ValueError):
            return None
        if candidate.suffix.lower() != ".png" or not candidate.is_file():
            return None
        return candidate

    def load_logo(self, ref: str) -> Image.Image | None:
        path = self.resolve_ref(ref)
        if path is None:
            return None
        try:
            with Image.open(path) as img:
                return img.convert("RGBA")
        except (OSError, UnidentifiedImageError):
            return None

    def brand_info(self, ref: str) -> dict[str, Any]:
        """Human name + output slug for a library logo ref."""
        parts = str(ref or "").replace("\\", "/").split("/")
        if len(parts) != 5:
            return {"name": "Logo", "slug": "logos"}
        category, brand_folder = parts[0], parts[1]
        tmdb_id, name = _brand_name(brand_folder)
        return {
            "name": name or brand_folder,
            "slug": f"{category}-{brand_folder}",
            "category": category,
            "tmdb_id": tmdb_id,
        }


class LogoStore:
    """In-memory LRU of uploaded logos keyed by short content tokens."""

    def __init__(self, max_items: int = 12) -> None:
        self._items: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._max = max_items

    def put(self, filename: str, data: bytes) -> dict[str, Any]:
        if not data:
            raise ValueError("The uploaded file is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError("Logo file is larger than 15 MB")
        try:
            with Image.open(io.BytesIO(data)) as img:
                if img.width > MAX_UPLOAD_DIMENSION or img.height > MAX_UPLOAD_DIMENSION:
                    raise ValueError("Logo dimensions must be 12000 px or smaller")
                if img.format not in ("PNG", "JPEG", "WEBP"):
                    raise ValueError("Upload a PNG, JPG or WebP logo")
                image = img.convert("RGBA")
            image.load()
        except ValueError:
            raise
        except (UnidentifiedImageError, OSError) as exc:
            raise ValueError("That file is not a readable image") from exc

        raw_name = Path(str(filename or "logo.png").replace("\\", "/")).name or "logo.png"
        display_name = raw_name[:120]
        stem_source = Path(display_name).stem.lower()
        stem = re.sub(r"[^a-z0-9_-]+", "-", stem_source).strip("-")[:40] or "logo"
        token = hashlib.sha1(data).hexdigest()[:20]
        entry = {
            "token": token,
            "name": display_name,
            "width": image.width,
            "height": image.height,
            "stem": stem,
            "image": image,
        }
        self._items[token] = entry
        self._items.move_to_end(token)
        while len(self._items) > self._max:
            self._items.popitem(last=False)
        return {"token": token, "name": display_name, "width": image.width, "height": image.height, "stem": stem}

    def get(self, token: str) -> dict[str, Any] | None:
        entry = self._items.get(str(token or ""))
        if entry is not None:
            self._items.move_to_end(token)
        return entry


def decode_upload_data(data_url: str) -> bytes:
    text = str(data_url or "").strip()
    match = DATA_URL_RE.match(text)
    payload = match.group(1) if match else text
    try:
        return base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("The upload data could not be decoded") from exc
