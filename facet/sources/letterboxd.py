"""Letterboxd public list import (resolved to TMDb items via title search)."""

from __future__ import annotations

import html
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from .. import env as _env  # noqa: F401
from ..filtering import is_blocked
from .tmdb import _tmdb, fetch_item_keywords

LETTERBOXD_BASE = "https://letterboxd.com"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
# Each list entry is an ``<li class="posteritem ...">...</li>`` block. Older
# Letterboxd markup puts data-item-* on the ``<li>``; current markup puts them
# on the inner LazyPoster ``<div>``, so read attributes from the whole block.
_ITEM_BLOCK_RE = re.compile(
    r'<li\b[^>]*\bclass="[^"]*\bposteritem\b[^"]*"[^>]*>.*?</li>',
    re.IGNORECASE | re.DOTALL,
)
_TMDB_ID_RE = re.compile(r'data-tmdb-id="(\d+)"')
_TMDB_TYPE_RE = re.compile(r'data-tmdb-type="(movie|tv)"')
_MAX_PAGES = 8
_RETRY_STATUSES = {403, 429, 500, 502, 503, 504}


def parse_letterboxd_url(url: str) -> tuple[str, str]:
    """Return ``(username, list_slug)`` from a Letterboxd list URL or shorthand."""
    cleaned = (url or "").strip()
    match = re.search(
        r"letterboxd\.com/([^/\s?#]+)/list/([^/\s?#]+)", cleaned, re.IGNORECASE
    )
    if match:
        return match.group(1), match.group(2)
    match = re.match(r"^([^/\s]+)/list/([^/\s]+)/?$", cleaned)
    if match:
        return match.group(1), match.group(2)
    raise ValueError(f"Could not parse Letterboxd URL: {url!r}")


def parse_item_name(raw: str) -> tuple[str, str]:
    """Split a Letterboxd item label such as ``'Arrival (2016)'`` into title/year."""
    text = html.unescape(raw or "").strip()
    match = re.match(r"^(.*?)\s*\((\d{4})\)\s*$", text)
    if match:
        return match.group(1).strip(), match.group(2)
    return text, ""


def _get_html(url: str) -> str:
    """GET a Letterboxd page, retrying transient blocks and 5xx responses once."""
    last_error = ""
    for attempt in range(2):
        try:
            response = requests.get(url, headers=_HEADERS, timeout=25)
        except requests.RequestException as exc:
            last_error = f"Letterboxd request failed: {exc}"
        else:
            status = getattr(response, "status_code", 200)
            text = getattr(response, "text", "") or ""
            challenged = bool(
                re.search(r"<title>\s*Just a moment", text, re.IGNORECASE)
            )
            if status == 404:
                raise SystemExit(
                    "  ✗  List not found on Letterboxd (404). It may be private or deleted."
                )
            if status in _RETRY_STATUSES or challenged:
                if attempt == 0:
                    time.sleep(1.0)
                    continue
                if status == 403:
                    raise SystemExit(
                        "  ✗  Letterboxd refused the request (HTTP 403). Private lists "
                        "cannot be imported; try again in a moment."
                    )
                if challenged:
                    raise SystemExit(
                        "  ✗  Letterboxd blocked the request with a browser challenge. "
                        "Try again later."
                    )
            if status >= 400:
                raise SystemExit(f"  ✗  Letterboxd returned HTTP {status}.")
            return text
        if attempt == 0:
            time.sleep(1.0)
            continue
    raise SystemExit(f"  ✗  {last_error or 'Letterboxd request failed.'}")


def _attr(fragment: str, name: str) -> str:
    match = re.search(
        rf"""\b{re.escape(name)}\s*=\s*(?:"([^"]*)"|'([^']*)')""", fragment
    )
    if not match:
        return ""
    value = match.group(1) if match.group(1) is not None else match.group(2)
    return html.unescape(value or "").strip()


def _parse_list_entries(page_html: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    for match in _ITEM_BLOCK_RE.finditer(page_html or ""):
        block = match.group(0)
        slug = _attr(block, "data-item-slug")
        if not slug:
            continue
        name = _attr(block, "data-item-name") or _attr(block, "data-item-full-display-name")
        title, year = parse_item_name(name)
        entries.append({"slug": slug, "name": name, "title": title, "year": year})
    return entries


def _fetch_list_entries(url: str, limit: int) -> list[dict[str, str]]:
    user, slug = parse_letterboxd_url(url)
    base = f"{LETTERBOXD_BASE}/{user}/list/{slug}/"
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    page = 1
    while len(entries) < limit and page <= _MAX_PAGES:
        page_url = base if page == 1 else f"{base}page/{page}/"
        try:
            page_html = _get_html(page_url)
        except SystemExit as exc:
            if page == 1 or not entries:
                raise
            # A later page can be rate-limited/blocked while the first page is
            # usable; keep the entries already collected instead of failing.
            print(f"  !  {str(exc).replace('  ✗', '').strip()} Using {len(entries)} item(s) from earlier pages.")
            break
        rows = _parse_list_entries(page_html)
        added = 0
        for row in rows:
            if row["slug"] in seen:
                continue
            seen.add(row["slug"])
            entries.append(row)
            added += 1
            if len(entries) >= limit:
                break
        if added == 0:
            break
        page += 1
    return entries


def _normalize_title(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def _search_movie(title: str, year: str) -> dict[str, Any] | None:
    """Find one TMDb movie matching both the Letterboxd title and release year."""
    base_params = {"query": title, "language": "en-US", "page": 1}
    wanted = _normalize_title(title)
    attempts = [{**base_params, "year": year}, base_params] if year else [base_params]
    for params in attempts:
        data = _tmdb("/search/movie", params, verbose=False)
        results = data.get("results") or [] if isinstance(data, dict) else []
        for index, item in enumerate(results):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            release_year = str(item.get("release_date") or "")[:4]
            if year and release_year != year:
                continue
            titles = {
                _normalize_title(str(item.get("title") or "")),
                _normalize_title(str(item.get("original_title") or "")),
            }
            if wanted and wanted not in titles:
                continue
            return {**item, "media_type": "movie"}
    return None


def _film_page_tmdb(slug: str) -> tuple[str, int] | None:
    """Fallback: read the TMDb id embedded in a Letterboxd film page."""
    try:
        response = requests.get(
            f"{LETTERBOXD_BASE}/film/{slug}/", headers=_HEADERS, timeout=25
        )
    except requests.RequestException:
        return None
    if getattr(response, "status_code", 0) != 200:
        return None
    text = response.text or ""
    id_match = _TMDB_ID_RE.search(text)
    if not id_match:
        return None
    type_match = _TMDB_TYPE_RE.search(text)
    kind = type_match.group(1) if type_match else "movie"
    return kind, int(id_match.group(1))


def fetch_letterboxd_items(
    url: str, count: int, sort: str | None = None
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """Import up to ``count`` titles from a public Letterboxd list, in list order.

    Letterboxd has no public API, so list pages are read directly (one request
    per 100 entries) and each entry is matched to TMDb by title + year. Entries
    with an unusual title or missing year fall back to the TMDb id embedded in
    the Letterboxd film page. ``sort`` is accepted for parity with MDBList and
    ignored: Letterboxd lists keep their own order.
    """
    user, slug = parse_letterboxd_url(url)
    label = re.sub(r"[^\w]+", "_", slug.strip().lower()).strip("_") or f"{user}_{slug}"

    print(f"  Fetching Letterboxd list: {user}/{slug} …")
    entries = _fetch_list_entries(url, count * 2)
    print(f"  Found {len(entries)} items.\n")

    def resolve_entry(entry: dict[str, str]) -> tuple[str, dict[str, Any]] | None:
        kind = "movie"
        item: dict[str, Any] | None = None
        title, year = entry["title"], entry["year"]

        fallback: tuple[str, int] | None = None
        if year:
            item = _search_movie(title, year)
        else:
            fallback = _film_page_tmdb(entry["slug"])

        if item is None:
            if fallback is None:
                fallback = _film_page_tmdb(entry["slug"])
            if fallback is not None:
                kind, tmdb_id = fallback
                detail = _tmdb(f"/{kind}/{tmdb_id}", {"language": "en-US"}, verbose=False)
                if isinstance(detail, dict) and detail.get("id"):
                    item = {**detail, "media_type": kind}

        if item is None and not year:
            hit = _search_movie(title, "")
            if hit is not None:
                item = hit
                kind = "movie"

        if item is None:
            return None
        if not (item.get("backdrop_path") or item.get("poster_path")):
            return None
        if is_blocked(item):
            return None
        # Letterboxd lists have no keyword filter; check the resolved TMDb item's
        # keywords so explicit/porn titles are rejected like other sources.
        keywords = fetch_item_keywords(kind, item.get("id"))
        if keywords and is_blocked(item, keywords=keywords):
            return None
        return kind, item

    def resolve(entry: dict[str, str]) -> tuple[str, dict[str, Any]] | None:
        # One unresolvable/broken entry must not abort the whole list import.
        try:
            return resolve_entry(entry)
        except Exception:
            return None

    candidates = entries[: max(1, count * 2)]
    results: list[tuple[str, dict[str, Any]]] = []
    if entries:
        with ThreadPoolExecutor(
            max_workers=min(6, len(candidates)), thread_name_prefix="facet-letterboxd"
        ) as pool:
            for resolved in pool.map(resolve, candidates):
                if resolved is None:
                    continue
                results.append(resolved)
                if len(results) >= count:
                    break

    return label, results
