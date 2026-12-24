"""Fanart.tv artwork lookup (preferred over TMDb backdrops when available).

Responses are cached as JSON next to the TMDb cache so repeated renders do not
re-hit the Fanart API for every title.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import requests

from .. import env as _env  # noqa: F401
from ..paths import cache_dir
from .tmdb import _tmdb

FANART_BASE = "https://webservice.fanart.tv/v3"
CACHE_EXPIRATION_SECONDS = 604800


def _api_key() -> str | None:
    return os.getenv("FANART_API_KEY")


def _cache_file(key: str) -> Path:
    safe = hashlib.md5(key.encode("utf-8")).hexdigest()[:16]
    return cache_dir() / f"fanart_{key.split(':')[0]}_{safe}.json"


def _fanart_get(kind: str, remote_id: Any) -> dict[str, Any] | None:
    api_key = _api_key()
    if not api_key or not remote_id:
        return None

    endpoint = "tv" if kind == "tv" else "movies"
    cache_file = _cache_file(f"{kind}:{remote_id}")
    if cache_file.exists():
        try:
            age = time.time() - cache_file.stat().st_mtime
            if age < CACHE_EXPIRATION_SECONDS:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except Exception:
            pass

    try:
        r = requests.get(
            f"{FANART_BASE}/{endpoint}/{remote_id}",
            params={"api_key": api_key},
            timeout=15,
        )
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and data:
            cache_dir().mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )
            return data
    except Exception:
        pass
    return None


def fanart_tv(tvdb_id: Any) -> dict[str, Any] | None:
    return _fanart_get("tv", tvdb_id)


def fanart_movie(tmdb_id: Any) -> dict[str, Any] | None:
    return _fanart_get("movie", tmdb_id)


def best_fanart_url(data: dict[str, Any] | None, kind: str) -> str | None:
    if not data:
        return None
    keys = ["tvthumb", "showbackground"] if kind == "tv" else ["moviethumb", "moviebackground"]
    for key in keys:
        en = [c for c in data.get(key, []) if c.get("lang") == "en"]
        if en:
            return sorted(en, key=lambda c: int(c.get("likes", 0)), reverse=True)[0]["url"]
    return None


def get_external_ids(kind: str, tmdb_id: Any) -> dict[str, Any]:
    try:
        res = _tmdb(f"/{kind}/{tmdb_id}/external_ids", verbose=False)
        return res if isinstance(res, dict) else {}
    except Exception:
        return {}
