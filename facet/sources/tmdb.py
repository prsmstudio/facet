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
from ..filtering import BLOCKED_KEYWORD_IDS, is_blocked
from ..paths import cache_dir

TMDB_BASE = "https://api.themoviedb.org/3"
TMDB_IMG_BASE = "https://image.tmdb.org/t/p"
BACKDROP_SIZE = "w1280"
POSTER_SIZE = "w780"
CACHE_EXPIRATION_SECONDS = 604800
WATCH_REGION = os.getenv("TMDB_WATCH_REGION", "US")
#: TMDb discover accepts ``without_keywords``; exclude porn/erotic-title tags up front.
WITHOUT_KEYWORDS = ",".join(str(kid) for kid in sorted(BLOCKED_KEYWORD_IDS))

CURATED_OPTIONS: list[dict[str, str]] = [
    {"id": "popular", "name": "Popular", "note": "What TMDb users are watching now"},
    {"id": "trending", "name": "Trending", "note": "Today's rising films and series"},
    {"id": "top_rated", "name": "Top rated", "note": "The highest-rated catalogue"},
    {"id": "upcoming-movies", "name": "Upcoming films", "note": "Films still on the way"},
]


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


def _tmdb(
    endpoint: str, params: dict[str, Any] | None = None, *, verbose: bool = True
) -> dict[str, Any]:
    api_key = _api_key()
    if not api_key:
        if verbose:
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
                if verbose:
                    print(f"  ⚡ CACHE HIT (Disk)! Reusing data for: {endpoint} (Age: {int(file_age)}s)")
                return data
        except Exception:
            pass

    if verbose:
        print(f"  🌐 CACHE MISS! Fetching fresh data from TMDb API for: {endpoint}")
    url = f"{TMDB_BASE}{endpoint}"
    try:
        cache_dir().mkdir(parents=True, exist_ok=True)
        r = requests.get(url, params=p, timeout=15)
        if r.status_code == 200:
            data = r.json()
            if verbose and "results" in data:
                for item in data["results"]:
                    title_name = item.get("title") or item.get("name") or "Unknown Asset"
                    print(f"  🎬 Processing item: {item.get('id')} | {title_name}")
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            return data
        if verbose:
            print(f"  ⚠️ TMDb request failed for {endpoint}: HTTP {r.status_code}")
    except Exception as exc:
        if verbose:
            print(f"  ⚠️ Request failed for {endpoint}: {exc}")
    return {}


def fetch_item_keywords(kind: str, item_id: Any) -> list[dict[str, Any]]:
    """Return TMDb keyword rows for one movie/TV item (disk-cached via ``_tmdb``)."""
    if kind not in ("movie", "tv") or item_id is None:
        return []
    data = _tmdb(f"/{kind}/{item_id}/keywords", verbose=False)
    rows = data.get("keywords") or data.get("results") or []
    return [
        row
        for row in rows
        if isinstance(row, dict) and row.get("id") is not None
    ]


def _attach_keywords(
    rows: list[tuple[str, dict[str, Any]]],
) -> list[tuple[str, dict[str, Any]]]:
    """Attach TMDb keywords to candidates from non-discover endpoints.

    Curated lists, person credits and collections cannot use TMDb's
    ``without_keywords`` filter, so fetch keywords for candidates that survive
    the cheap text checks and let the final ``is_blocked`` pass reject them.
    """
    enriched: list[tuple[str, dict[str, Any]]] = []
    for kind, item in rows:
        if (
            is_blocked(item)
            or not item.get("id")
            or not (item.get("backdrop_path") or item.get("poster_path"))
        ):
            enriched.append((kind, item))
            continue
        keywords = fetch_item_keywords(kind, item.get("id"))
        if keywords:
            item = {**item, "keywords": keywords}
        enriched.append((kind, item))
    return enriched


def _pull_tv(
    extra: dict[str, Any], count: int, *, verbose: bool = True
) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    for page in range(1, 6):
        data = _tmdb(
            "/discover/tv",
            {
                "sort_by": "popularity.desc",
                "page": page,
                "language": "en-US",
                "include_adult": False,
                "without_keywords": WITHOUT_KEYWORDS,
                **extra,
            },
            verbose=verbose,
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


def _pull_movies(
    extra: dict[str, Any], count: int, *, verbose: bool = True
) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    for page in range(1, 6):
        data = _tmdb(
            "/discover/movie",
            {
                "sort_by": "popularity.desc",
                "page": page,
                "language": "en-US",
                "include_adult": False,
                "without_keywords": WITHOUT_KEYWORDS,
                **extra,
            },
            verbose=verbose,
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


def fetch_titles(
    tmdb_id: Any, id_type: str, count: int, *, verbose: bool = True
) -> list[tuple[str, dict[str, Any]]]:
    """Fetch media items for a curated chart or any supported TMDb entity."""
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
        combined = _pull_tv({"with_networks": clean_id}, count, verbose=verbose)
    elif id_type == "company":
        tv = [] if only_movies else _pull_tv({"with_companies": clean_id}, count, verbose=verbose)
        movies = [] if only_tv else _pull_movies({"with_companies": clean_id}, count, verbose=verbose)
        combined = tv + movies
    elif id_type == "provider":
        tv = [] if only_movies else _pull_tv(
            {"with_watch_providers": clean_id, "watch_region": WATCH_REGION},
            count,
            verbose=verbose,
        )
        movies = [] if only_tv else _pull_movies(
            {"with_watch_providers": clean_id, "watch_region": WATCH_REGION},
            count,
            verbose=verbose,
        )
        combined = tv + movies
    elif id_type == "genre":
        movies = [] if only_tv else _pull_movies({"with_genres": clean_id}, count, verbose=verbose)
        tv = [] if only_movies else _pull_tv({"with_genres": clean_id}, count, verbose=verbose)
        combined = movies + tv
    elif id_type == "keyword":
        movies = [] if only_tv else _pull_movies({"with_keywords": clean_id}, count, verbose=verbose)
        tv = [] if only_movies else _pull_tv({"with_keywords": clean_id}, count, verbose=verbose)
        combined = movies + tv
    elif id_type == "person":
        # /discover ignores with_people on TMDb, so read the person's actual
        # combined credits (cast + crew) and filter to the requested media.
        credits = _tmdb(
            f"/person/{clean_id}/combined_credits",
            {"language": "en-US"},
            verbose=verbose,
        )
        rows: list[tuple[str, dict[str, Any]]] = []
        for bucket in ("cast", "crew"):
            for item in credits.get(bucket) or []:
                kind = str(item.get("media_type") or "").lower()
                if kind not in ("movie", "tv") or not item.get("id"):
                    continue
                if only_movies and kind != "movie":
                    continue
                if only_tv and kind != "tv":
                    continue
                rows.append((kind, item))
        combined = rows
    elif id_type == "director":
        # Curated director walls are built from films the person directed
        # (not acting credits or TV), ranked by TMDb popularity.
        if only_tv:
            combined = []
        else:
            credits = _tmdb(
                f"/person/{clean_id}/movie_credits",
                {"language": "en-US"},
                verbose=verbose,
            )
            combined = [
                ("movie", {**item, "media_type": "movie"})
                for item in (credits.get("crew") or [])
                if isinstance(item, dict)
                and item.get("id")
                and str(item.get("job") or "").strip().lower() == "director"
            ]
    elif id_type == "collection":
        if only_tv:
            combined = []
        else:
            collection = _tmdb(f"/collection/{clean_id}", verbose=verbose)
            parts = collection.get("parts", []) if isinstance(collection, dict) else []
            combined = [
                ("movie", {**part, "media_type": "movie"})
                for part in parts
                if isinstance(part, dict) and part.get("id")
            ]
    else:
        raise SystemExit(f"  Unknown --type '{id_type}'.")

    # Non-discover endpoints cannot pass without_keywords; fetch keywords for
    # their candidates so curated/person/collection/director filtering matches discover.
    if id_type in ("curated", "person", "collection", "director"):
        combined = _attach_keywords(combined)

    # Filter + sort by popularity + dedupe, stopping at count valid titles.
    combined = [
        (kind, item)
        for kind, item in combined
        if not is_blocked(item)
        and (item.get("backdrop_path") or item.get("poster_path"))
        and item.get("id")
    ]
    if id_type == "person":
        # Films lead a person's mixed wall; series fill in after (or when the
        # series filter is chosen). Guest spots on popular talk shows would
        # otherwise crowd out the films people actually recognise.
        combined_sorted = sorted(
            combined,
            key=lambda kt: (
                0 if kt[0] == "movie" else 1,
                -float(kt[1].get("popularity", 0) or 0),
            ),
        )
    else:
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
    if id_type == "curated":
        return str(raw_id).strip().lower().replace("_", "-")
    _, clean_id, _, _ = parse_media_filter(raw_id)
    try:
        if id_type == "network":
            return _tmdb(f"/network/{clean_id}").get("name", "") or ""
        if id_type == "company":
            return _tmdb(f"/company/{clean_id}").get("name", "") or ""
        if id_type == "provider":
            target = int(clean_id)
            for endpoint in ("/watch/providers/tv", "/watch/providers/movie"):
                providers = _tmdb(endpoint, {"watch_region": WATCH_REGION}).get("results", [])
                match = next(
                    (p for p in providers if int(p.get("provider_id", -1)) == target), None
                )
                if match:
                    return match.get("provider_name", "") or ""
            return ""
        if id_type == "genre":
            target = int(clean_id)
            all_genres = (
                _tmdb("/genre/movie/list", {"language": "en-US"}, verbose=False).get("genres", [])
                + _tmdb("/genre/tv/list", {"language": "en-US"}, verbose=False).get("genres", [])
            )
            match = next(
                (g for g in all_genres if int(g.get("id", -1)) == target), None
            )
            return (match.get("name", "") if match else "") or ""
        if id_type == "keyword":
            return _tmdb(f"/keyword/{clean_id}", verbose=False).get("name", "") or ""
        if id_type == "collection":
            return _tmdb(f"/collection/{clean_id}", verbose=False).get("name", "") or ""
        if id_type in ("person", "director"):
            return _tmdb(f"/person/{clean_id}", verbose=False).get("name", "") or ""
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


def _search_row(item_id: Any, name: str, subtitle: str) -> dict[str, str]:
    return {"id": str(item_id), "name": name, "subtitle": subtitle}


def search_entities(id_type: str, query: str, limit: int = 8) -> list[dict[str, str]]:
    """Resolve a human name to TMDb IDs for the Studio source picker.

    TMDb has no network search endpoint, so ``network`` returns an empty list and
    the Studio asks for a numeric ID instead.
    """
    id_type = normalize_id_type(id_type)
    q = (query or "").strip()
    limit = max(1, min(int(limit or 8), 12))

    if id_type == "curated":
        needle = q.lower()
        rows = [
            _search_row(opt["id"], opt["name"], opt["note"])
            for opt in CURATED_OPTIONS
            if not needle or needle in opt["name"].lower() or needle in opt["id"].lower()
        ]
        return rows[:limit]

    if id_type in ("company", "keyword", "collection", "person", "director"):
        if not q:
            return []
        endpoint = {
            "company": "/search/company",
            "keyword": "/search/keyword",
            "collection": "/search/collection",
            "person": "/search/person",
            "director": "/search/person",
        }[id_type]
        data = _tmdb(endpoint, {"query": q, "page": 1}, verbose=False)
        ranked: list[tuple[tuple[int, int], dict[str, str]]] = []
        for index, item in enumerate(data.get("results", [])):
            item_id = item.get("id")
            name = item.get("name") or item.get("title") or ""
            if item_id is None or not name:
                continue
            rank = (0, index)
            if id_type == "company":
                country = item.get("origin_country") or ""
                subtitle = "Studio / company" + (f" · {country}" if country else "")
            elif id_type == "keyword":
                subtitle = "Keyword"
            elif id_type == "collection":
                subtitle = "Movie collection"
            else:
                dept = item.get("known_for_department") or "Person"
                known = ", ".join(
                    (k.get("title") or k.get("name") or "")
                    for k in (item.get("known_for") or [])[:2]
                    if isinstance(k, dict)
                )
                if id_type == "director":
                    # Directing credits lead, but actor-directors whose TMDb
                    # department is Acting (e.g. Clint Eastwood) stay selectable.
                    is_directing = str(dept).strip().lower() == "directing"
                    rank = (0 if is_directing else 1, index)
                    prefix = "Director" if is_directing else dept
                else:
                    prefix = dept
                subtitle = prefix + (f" · {known}" if known else "")
            ranked.append((rank, _search_row(item_id, name, subtitle)))
        if id_type == "director":
            ranked.sort(key=lambda pair: pair[0])
        return [row for _, row in ranked[:limit]]

    if id_type == "provider":
        providers: dict[int, dict[str, Any]] = {}
        for endpoint in ("/watch/providers/tv", "/watch/providers/movie"):
            data = _tmdb(endpoint, {"watch_region": WATCH_REGION}, verbose=False)
            for item in data.get("results", []):
                pid = item.get("provider_id")
                if pid is None:
                    continue
                priority = int(item.get("display_priority", 999) or 999)
                existing = providers.get(pid)
                if existing is None or priority < existing["priority"]:
                    providers[pid] = {
                        "name": item.get("provider_name") or f"Provider {pid}",
                        "priority": priority,
                    }
        needle = q.lower()
        matches = [
            (int(pid), p["name"], p["priority"])
            for pid, p in providers.items()
            if not needle or needle in p["name"].lower()
        ]
        matches.sort(
            key=lambda row: (
                0 if row[1].lower().startswith(needle) else 1 if needle else 0,
                row[2],
                row[1].lower(),
            )
        )
        return [
            _search_row(pid, name, f"Streaming provider · ID {pid}")
            for pid, name, _ in matches[:limit]
        ]

    if id_type == "genre":
        genres: dict[int, str] = {}
        for endpoint in ("/genre/movie/list", "/genre/tv/list"):
            data = _tmdb(endpoint, {"language": "en-US"}, verbose=False)
            for item in data.get("genres", []):
                gid = item.get("id")
                if gid is not None:
                    genres.setdefault(int(gid), item.get("name") or f"Genre {gid}")
        needle = q.lower()
        rows = [
            _search_row(gid, name, f"Genre · ID {gid}")
            for gid, name in sorted(genres.items(), key=lambda kv: kv[1].lower())
            if not needle or needle in name.lower()
        ]
        return rows[:limit]

    return []
