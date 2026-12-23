"""Resolve and cache title artwork (Fanart preferred, TMDb fallback)."""

from __future__ import annotations

import hashlib
import io
import os
import time
from typing import Any

import requests
from PIL import Image

from ..paths import image_cache_dir
from . import fanart
from .tmdb import BACKDROP_SIZE, POSTER_SIZE, TMDB_IMG_BASE


def resolve_image(kind: str, item: dict[str, Any], prefer_poster: bool = False) -> Image.Image | None:
    """Return an RGBA PIL image for a title, downloading and caching on first use."""
    tmdb_id = item["id"]
    url: str | None = None

    if prefer_poster:
        pp = item.get("poster_path")
        if pp:
            url = f"{TMDB_IMG_BASE}/{POSTER_SIZE}{pp}"
    else:
        if os.getenv("FANART_API_KEY"):
            if kind == "tv":
                ext = fanart.get_external_ids("tv", tmdb_id)
                tvdb_id = ext.get("tvdb_id")
                if tvdb_id:
                    url = fanart.best_fanart_url(fanart.fanart_tv(tvdb_id), "tv")
            else:
                url = fanart.best_fanart_url(fanart.fanart_movie(tmdb_id), "movie")
        if not url:
            bp = item.get("backdrop_path")
            if bp:
                url = f"{TMDB_IMG_BASE}/{BACKDROP_SIZE}{bp}"
        if not url:
            pp = item.get("poster_path")
            if pp:
                url = f"{TMDB_IMG_BASE}/{POSTER_SIZE}{pp}"

    if not url:
        return None

    filename = url.split("/")[-1].split("?")[0]
    if not filename:
        filename = hashlib.md5(url.encode("utf-8")).hexdigest() + ".jpg"
    local_path = image_cache_dir() / filename

    # 1. Local cache hit
    if local_path.exists():
        try:
            return Image.open(local_path).convert("RGBA")
        except Exception:
            local_path.unlink(missing_ok=True)

    # 2. Download and commit to cache
    image_cache_dir().mkdir(parents=True, exist_ok=True)
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=20)
            r.raise_for_status()
            with open(local_path, "wb") as f:
                f.write(r.content)
            return Image.open(io.BytesIO(r.content)).convert("RGBA")
        except Exception:
            if attempt == 2:
                return None
            time.sleep(1)
    return None
