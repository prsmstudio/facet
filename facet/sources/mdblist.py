"""MDBList list import (resolved to TMDb items via IMDb IDs)."""

from __future__ import annotations

import os
import re
from typing import Any

import requests

from .. import env as _env  # noqa: F401
from ..filtering import is_blocked
from .tmdb import _tmdb


def parse_mdblist_url(url: str) -> tuple[str, str]:
    url = url.strip().rstrip("/")
    m = re.search(r"mdblist\.com/lists/([^/]+)/([^/]+)$", url)
    if m:
        return m.group(1), m.group(2)
    m = re.match(r"^([^/\s]+)/([^/\s]+)$", url)
    if m and "." not in url and ":" not in url:
        return m.group(1), m.group(2)
    raise ValueError(f"Could not parse MDBList URL: {url!r}")


def fetch_mdblist_items(
    url: str, count: int, sort: str | None = None
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    username, slug = parse_mdblist_url(url)
    label = re.sub(r"[^\w]+", "_", slug.strip().lower()).strip("_") or f"{username}_{slug}"
    key = {"apikey": os.getenv("MDBLIST_API_KEY")}

    print(f"  Fetching MDBList: {username}/{slug} …")
    try:
        r = requests.get(f"https://api.mdblist.com/lists/user/{username}", params=key, timeout=20)
        r.raise_for_status()
        user_lists = r.json()
    except Exception as exc:
        raise SystemExit(f"  ✗  {exc}") from exc

    matched = next(
        (l for l in user_lists if str(l.get("slug", "")).lower() == slug.lower()), None
    )
    if not matched:
        raise SystemExit(f"  ✗  List '{slug}' not found.")

    list_id = matched["id"]
    print(f"  Found: '{matched.get('name', slug)}' (id={list_id})")

    params: dict[str, Any] = {**key}
    if sort:
        parts = sort.lower().split(".")
        params["sort"] = parts[0]
        params["order"] = parts[1] if len(parts) > 1 else "desc"

    try:
        r = requests.get(f"https://api.mdblist.com/lists/{list_id}/items", params=params, timeout=20)
        r.raise_for_status()
        data = r.json()
    except Exception as exc:
        raise SystemExit(f"  ✗  {exc}") from exc

    raw_items = data if isinstance(data, list) else data.get("movies", []) + data.get("shows", [])
    print(f"  Found {len(raw_items)} items.\n")

    results: list[tuple[str, dict[str, Any]]] = []
    for entry in raw_items[: count * 2]:
        imdb_id = entry.get("imdb_id") or entry.get("imdb")
        mediatype = entry.get("mediatype", "")
        if not imdb_id:
            continue
        kind = "tv" if mediatype == "show" else "movie"
        try:
            find = _tmdb(f"/find/{imdb_id}", {"external_source": "imdb_id"})
            hits = find.get("tv_results" if kind == "tv" else "movie_results", [])
            if not hits:
                continue
            tmdb_item = hits[0]
        except Exception:
            continue
        if not (tmdb_item.get("backdrop_path") or tmdb_item.get("poster_path")):
            continue
        if is_blocked(tmdb_item):
            continue
        results.append((kind, tmdb_item))
        if len(results) >= count:
            break

    return label, results
