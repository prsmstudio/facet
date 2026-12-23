"""TMDb API helpers with a disk cache and title discovery."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

import requests

from .. import env as _env  # noqa: F401
from ..filtering import is_blocked
from ..paths import cache_dir

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_BASE = "https://image.tmdb.org/t/p"
BACKDROP_SIZE = "w1280"
POSTER_SIZE = "w780"
CACHE_EXPIRATION_SECONDS = 604800


def _api_key() -> str | None:
    return os.getenv("TMDB_API_KEY")


def normalize_id_type(id_type: str | None) -> str:
    value = (id_type or "").strip().lower()
    if value in ("production_company", "production-companies"):
        return "company"
    return value


def parse_media_filter(raw_id: Any) -> tuple[str, str, bool, bool]:
    """Return (target, clean_id, only_movies, only_tv) for ``213-movies`` style IDs."""
    target = str(raw_id).lower().strip()
    only_movies = "-movies" in target
    only_tv = "-tv" in target
    clean = target.replace("-movies", "").replace("-tv", "")
    return target, clean, only_movies, only_tv


def _tmdb(endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    api_key = _api_key()
    if not api_key:
        print("  ❌ CRITICAL: No TMDb API key loaded.")
        return {}

    # Keep the original parameter/caching scheme so existing .tmdb_cache hits still work.
    p = dict(params or {})
    p["api_key"] = api_key
    p["include_adult"] = False

    safe_endpoint = endpoint.replace("/", "_").strip("_")
    hash_params = {k: v for k, v in p.items() if k != "api_key"}
    param_bytes = json.dumps(hash_params, sort_keys=True).encode("utf-8")
    param_hash = hashlib.md5(param_bytes).hexdigest()
    cache_file = cache_dir() / f"{safe_endpoint}_{param_hash}.json"

    if cache_file.exists():
        try:
            file_age = time.time() - cache_file.stat().st_mtime
            if file_age < CACHE_EXPIRATION_SECONDS:
                with open(cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                print(f"  ⚡ CACHE HIT (Disk)! Reusing data for: {endpoint} (Age: {int(file_age)}s)")
                return data
        except Exception:
            pass

    print(f"  🌐 CACHE MISS! Fetching fresh data from TMDb API for: {endpoint}")
    url = f"{TMDB_BASE}{endpoint}"
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        r = requests.get(url, params=p, timeout=15)
        if r.status_code == 200:
            data = r.json()
            if "results" in data:
                for item in data["results"]:
                    title_name = item.get("title") or item.get("name") or "Unknown Asset"
                    print(f"  🎬 Processing item: {item.get('id')} | {title_name}")
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return data
        print(f"  ⚠️ TMDb request failed for {endpoint}: HTTP {r.status_code}")
    except Exception as exc:
        print(f"  ⚠️ Request failed for {endpoint}: {exc}")
    return {}


def _pull_tv(extra: dict[str, Any], count: int) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    for page in range(1, 6):
        data = _tmdb(
            "/discover/tv",
            {
                "sort_by": "popularity.desc",
                "page": page,
                "language": "en-US",
                "include_adult": False,
                **extra,
            },
        )
        for item in data.get("results", []):
            if not (item.get("backdrop_path") or item.get("poster_path")):
                continue
            if is_blocked(item):
                continue
            items.append(("tv", item))
        if len(items) >= count:
            break
    return items[:count]


def _pull_movies(extra: dict[str, Any], count: int) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    for page in range(1, 6):
        data = _tmdb(
            "/discover/movie",
            {
                "sort_by": "popularity.desc",
                "page": page,
                "language": "en-US",
                "include_adult": False,
                **extra,
            },
        )
        for item in data.get("results", []):
            if not (item.get("backdrop_path") or item.get("poster_path")):
                continue
            if is_blocked(item):
                continue
            items.append(("movie", item))
        if len(items) >= count:
            break
    return items[:count]


def fetch_titles(tmdb_id: Any, id_type: str, count: int) -> list[tuple[str, dict[str, Any]]]:
    """Fetch media items for a curated keyword or a TMDb entity (network/company/provider/genre)."""
    id_type = normalize_id_type(id_type)
    target_id, clean_id, only_movies, only_tv = parse_media_filter(tmdb_id)
    combined: list[tuple[str, dict[str, Any]]] = []

    if id_type == "curated":
        print(f"  -> Pulling curated TMDb list: {target_id}")
        m_data: dict[str, Any] = {"results": []}
        t_data: dict[str, Any] = {"results": []}
        base = clean_id.split("-")[0]

        if base == "trending":
            if not only_tv:
                m_data = _tmdb("/trending/movie/day")
            if not only_movies:
                t_data = _tmdb("/trending/tv/day")
        elif base == "popular":
            if not only_tv:
                m_data = _tmdb("/movie/popular")
            if not only_movies:
                t_data = _tmdb("/tv/popular")
        elif base == "top_rated":
            if not only_tv:
                m_data = _tmdb("/movie/top_rated")
            if not only_movies:
                t_data = _tmdb("/tv/top_rated")
        elif base == "upcoming":
            # TMDb has no dedicated TV "upcoming" endpoint.
            if not only_tv:
                m_data = _tmdb("/movie/upcoming")
        else:
            raise SystemExit(f"  Unknown curated type: '{base}'.")

        combined = [("movie", i) for i in m_data.get("results", [])] + [
            ("tv", i) for i in t_data.get("results", [])
        ]
    elif id_type == "network":
        combined = _pull_tv({"with_networks": clean_id}, count)
    elif id_type == "company":
        tv = [] if only_movies else _pull_tv({"with_companies": clean_id}, count)
        movies = [] if only_tv else _pull_movies({"with_companies": clean_id}, count)
        combined = tv + movies
    elif id_type == "provider":
        tv = [] if only_movies else _pull_tv(
            {"with_watch_providers": clean_id, "watch_region": "US"}, count
        )
        movies = [] if only_tv else _pull_movies(
            {"with_watch_providers": clean_id, "watch_region": "US"}, count
        )
        combined = tv + movies
    elif id_type == "genre":
        movies = [] if only_tv else _pull_movies({"with_genres": clean_id}, count)
        tv = [] if only_movies else _pull_tv({"with_genres": clean_id}, count)
        combined = movies + tv
    else:
        raise SystemExit(f"  Unknown --type '{id_type}'.")

    # Filter + sort by popularity + dedupe, stopping at count valid titles.
    combined = [
        (kind, item)
        for kind, item in combined
        if not is_blocked(item)
        and (item.get("backdrop_path") or item.get("poster_path"))
        and item.get("id")
    ]
    combined_sorted = sorted(
        combined, key=lambda kt: float(kt[1].get("popularity", 0) or 0), reverse=True
    )
    seen: set[tuple[Any, Any]] = set()
    items: list[tuple[str, dict[str, Any]]] = []
    for kind, item in combined_sorted:
        key = (item.get("media_type", kind), item["id"])
        if key in seen:
            continue
        seen.add(key)
        items.append((kind, item))
        if len(items) >= count:
            break
    return items


def resolve_entity_name(raw_id: Any, id_type: str | None) -> str:
    """Resolve the display name for a TMDb network/company/provider/genre ID."""
    id_type = normalize_id_type(id_type)
    _, clean_id, _, _ = parse_media_filter(raw_id)
    try:
        if id_type == "network":
            return _tmdb(f"/network/{clean_id}").get("name", "") or ""
        if id_type == "company":
            return _tmdb(f"/company/{clean_id}").get("name", "") or ""
        if id_type == "provider":
            target = int(clean_id)
            for endpoint in ("/watch/providers/tv", "/watch/providers/movie"):
                providers = _tmdb(endpoint, {"watch_region": "US"}).get("results", [])
                match = next(
                    (p for p in providers if int(p.get("provider_id", -1)) == target), None
                )
                if match:
                    return match.get("provider_name", "") or ""
            return ""
        if id_type == "genre":
            target = int(clean_id)
            all_genres = (
                _tmdb("/genre/movie/list", {"language": "en-US"}).get("genres", [])
                + _tmdb("/genre/tv/list", {"language": "en-US"}).get("genres", [])
            )
            match = next(
                (g for g in all_genres if int(g.get("id", -1)) == target), None
            )
            return (match.get("name", "") if match else "") or ""
        if id_type == "curated":
            return clean_id.replace("_", "-")
    except (TypeError, ValueError, KeyError):
        return ""
    except Exception:
        return ""
    return ""


def fetch_label(raw_id: Any, id_type: str | None) -> str:
    """Filesystem/display-safe label for an entity ID (used for mixed-ID labels)."""
    id_type_norm = normalize_id_type(id_type)
    name = resolve_entity_name(raw_id, id_type_norm)
    if not name:
        return f"{id_type_norm}_{raw_id}"
    safe = re.sub(r"[^\w]+", "_", name.strip().lower()).strip("_")
    return safe or f"{id_type_norm}_{raw_id}"
