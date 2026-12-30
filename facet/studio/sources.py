"""Source catalogue for Studio: metadata, validation, search and preparation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from ..catalog import humanize_slug
from ..pipeline import slugify
from ..scoring import score_title
from ..sources.images import resolve_image
from ..sources.letterboxd import fetch_letterboxd_items, parse_letterboxd_url
from ..sources.mdblist import fetch_mdblist_items, parse_mdblist_url
from ..sources.tmdb import (
    CURATED_OPTIONS,
    fetch_titles,
    normalize_id_type,
    resolve_entity_name,
    search_entities,
)
from .models import SourceRequest

ProgressCallback = Callable[[str, float], None]


class SourceError(Exception):
    """A source problem that can be shown directly in the Studio UI."""


SOURCE_TYPES: list[dict[str, Any]] = [
    {
        "id": "network",
        "label": "Network",
        "input": "id",
        "searchable": False,
        "supports_media": True,
        "placeholder": "213",
        "hint": "TMDb has no network search. Enter the numeric network ID — 213 is Netflix.",
    },
    {
        "id": "provider",
        "label": "Streaming provider",
        "input": "id",
        "searchable": True,
        "supports_media": True,
        "placeholder": "8",
        "hint": "Watch providers in your TMDb region (TMDB_WATCH_REGION, default US). Search by name or enter the TMDb ID.",
    },
    {
        "id": "company",
        "label": "Studio or company",
        "input": "id",
        "searchable": True,
        "supports_media": True,
        "placeholder": "41077",
        "hint": "Production companies such as A24, HBO or Studio Ghibli.",
    },
    {
        "id": "person",
        "label": "Person",
        "input": "id",
        "searchable": True,
        "supports_media": True,
        "placeholder": "287",
        "hint": "Actors, directors and crew — their films and series together.",
    },
    {
        "id": "director",
        "label": "Director",
        "input": "id",
        "searchable": True,
        "supports_media": False,
        "placeholder": "525",
        "hint": "Films directed by one person, ranked by TMDb popularity. Search by name or enter the TMDb person ID.",
    },
    {
        "id": "collection",
        "label": "Movie collection",
        "input": "id",
        "searchable": True,
        "supports_media": False,
        "placeholder": "1241",
        "hint": "TMDb movie collections, such as a franchise. Films only.",
    },
    {
        "id": "keyword",
        "label": "Keyword",
        "input": "id",
        "searchable": True,
        "supports_media": True,
        "placeholder": "9715",
        "hint": "TMDb keywords describe themes and moods, such as 'superhero'.",
    },
    {
        "id": "genre",
        "label": "Genre",
        "input": "id",
        "searchable": True,
        "supports_media": True,
        "placeholder": "28",
        "hint": "Action, drama, animation and the rest of the TMDb genre list.",
    },
    {
        "id": "curated",
        "label": "Curated chart",
        "input": "curated",
        "searchable": False,
        "supports_media": False,
        "placeholder": "popular",
        "hint": "Ready-made TMDb charts.",
    },
    {
        "id": "mdblist",
        "label": "MDBList URL",
        "input": "url",
        "searchable": False,
        "supports_media": False,
        "placeholder": "https://mdblist.com/lists/username/list-slug",
        "hint": "Import a public MDBList. Needs MDBLIST_API_KEY in .env.",
    },
    {
        "id": "letterboxd",
        "label": "Letterboxd URL",
        "input": "url",
        "searchable": False,
        "supports_media": False,
        "placeholder": "https://letterboxd.com/username/list/list-slug/",
        "hint": "Import a public Letterboxd list in list order. No API key needed — titles are matched to TMDb.",
    },
]

SOURCE_TYPE_MAP: dict[str, dict[str, Any]] = {row["id"]: row for row in SOURCE_TYPES}
CURATED_BY_ID = {row["id"]: row for row in CURATED_OPTIONS}

SAMPLE_SOURCES: list[dict[str, Any]] = [
    {"type": "network", "ids": ["213"], "name": "Netflix", "note": "Network · 213"},
    {"type": "company", "ids": ["41077"], "name": "A24", "note": "Studio · 41077"},
    {"type": "person", "ids": ["287"], "name": "Brad Pitt", "note": "Person · 287"},
    {"type": "director", "ids": ["525"], "name": "Christopher Nolan", "note": "Director · 525"},
    {"type": "keyword", "ids": ["9715"], "name": "Superhero", "note": "Keyword · 9715"},
    {"type": "collection", "ids": ["1241"], "name": "Harry Potter", "note": "Collection · 1241"},
    {"type": "provider", "ids": ["9"], "name": "Prime Video", "note": "Provider · 9"},
    {"type": "curated", "ids": ["popular"], "name": "Popular now", "note": "Curated chart"},
]


@dataclass(frozen=True)
class SourceSpec:
    type: str
    ids: tuple[str, ...] = ()
    media: str = "all"
    url: str | None = None
    fetch_count: int = 60
    score_mode: str = "sqrt_age"

    def target_ids(self) -> list[str]:
        if self.type in ("network", "provider", "company", "genre", "keyword", "person", "director"):
            if self.media == "movies":
                return [f"{item}-movies" for item in self.ids]
            if self.media == "tv":
                return [f"{item}-tv" for item in self.ids]
        return list(self.ids)

    def canonical(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "ids": list(self.ids),
            "media": self.media,
            "url": self.url,
            "fetch_count": self.fetch_count,
            "score_mode": "" if self.type in ("mdblist", "letterboxd") else self.score_mode,
        }

    def key(self) -> str:
        raw = json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    @property
    def token(self) -> str:
        return self.key()[:16]


def build_source_spec(req: SourceRequest) -> SourceSpec:
    """Validate and normalise a Studio source request into a stable cached spec."""
    id_type = normalize_id_type(req.type)
    if id_type not in SOURCE_TYPE_MAP:
        raise ValueError(f"Unknown source type: {req.type!r}")
    if req.fetch_count < 4 or req.fetch_count > 120:
        raise ValueError("Title count must be between 4 and 120")
    if req.score_mode not in ("recency_bonus", "sqrt_age"):
        raise ValueError("Unknown ranking mode")

    raw_ids = [str(item).strip() for item in req.ids if str(item).strip()]

    if id_type in ("mdblist", "letterboxd"):
        url = (req.url or (raw_ids[0] if raw_ids else "")).strip()
        if not url:
            if id_type == "letterboxd":
                raise ValueError("Paste a Letterboxd list URL")
            raise ValueError("Paste an MDBList URL or username/list-slug")
        try:
            if id_type == "letterboxd":
                parse_letterboxd_url(url)
            else:
                parse_mdblist_url(url)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return SourceSpec(
            type=id_type,
            ids=(),
            media="all",
            url=url,
            fetch_count=req.fetch_count,
            score_mode="sqrt_age",
        )

    if id_type == "curated":
        if len(raw_ids) != 1:
            raise ValueError("Choose one curated chart")
        curated_id = raw_ids[0].strip().lower()
        if curated_id not in CURATED_BY_ID:
            raise ValueError(
                "Unknown curated chart. Choose one of: " + ", ".join(CURATED_BY_ID)
            )
        return SourceSpec(
            type=id_type,
            ids=(curated_id,),
            media="all",
            fetch_count=req.fetch_count,
            score_mode=req.score_mode,
        )

    clean: list[str] = []
    for raw in raw_ids:
        for piece in re.split(r"[\s,]+", raw):
            if not piece:
                continue
            if not piece.isdigit():
                raise ValueError(
                    f"“{piece}” is not a TMDb ID. Use a numeric ID, or search by name above."
                )
            value = int(piece)
            if value <= 0:
                raise ValueError("TMDb IDs must be positive numbers")
            clean.append(str(value))
    # Preserve order while removing duplicates.
    clean = list(dict.fromkeys(clean))
    if not clean:
        raise ValueError("Enter a TMDb ID or pick a search result")
    if len(clean) > 10:
        raise ValueError("Use up to 10 IDs in one source")

    media = req.media if SOURCE_TYPE_MAP[id_type]["supports_media"] else "all"
    if id_type == "collection":
        if req.media == "tv":
            raise ValueError("Movie collections only contain films — choose All or Movies")
        media = "all"

    return SourceSpec(
        type=id_type,
        ids=tuple(clean),
        media=media,
        fetch_count=req.fetch_count,
        score_mode=req.score_mode,
    )


@dataclass
class PreparedSource:
    spec: SourceSpec
    token: str
    name: str
    type: str
    type_label: str
    ids: list[str]
    media: str
    fetch_count: int
    score_mode: str
    slug: str
    titles: list[dict[str, Any]]
    t1_landscapes: list[Image.Image]
    t2_landscapes: list[dict[str, Any]]
    t2_portraits: list[dict[str, Any]]
    failed_images: int = 0

    def summary(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "type": self.type,
            "type_label": self.type_label,
            "ids": self.ids,
            "media": self.media,
            "fetch_count": self.fetch_count,
            "score_mode": self.score_mode,
            "name": self.name,
            "slug": self.slug,
            "title_count": len(self.titles),
            "titles": self.titles,
            "failed_images": self.failed_images,
        }

    def landscapes_for(self, layout: str) -> list[Any]:
        if layout == "t1":
            return self.t1_landscapes
        return self.t2_landscapes

    def portraits_for(self, layout: str) -> list[dict[str, Any]] | None:
        if layout == "t1":
            return None
        return self.t2_portraits


def search_sources(id_type: str, query: str, limit: int = 8) -> list[dict[str, str]]:
    id_type = normalize_id_type(id_type)
    info = SOURCE_TYPE_MAP.get(id_type)
    if not info or (not info.get("searchable") and id_type != "curated"):
        return []
    return search_entities(id_type, query, limit=limit)


def _year_of(item: dict[str, Any]) -> str:
    raw = item.get("release_date") or item.get("first_air_date") or ""
    return str(raw)[:4] if raw else ""


def _title_name(item: dict[str, Any]) -> str:
    return str(item.get("title") or item.get("name") or item.get("id") or "Untitled")


def _source_names(spec: SourceSpec) -> str:
    if spec.type == "curated":
        parts = [CURATED_BY_ID.get(raw, {}).get("name", raw.replace("-", " ").title()) for raw in spec.ids]
    else:
        parts = []
        for raw in spec.ids:
            name = resolve_entity_name(raw, spec.type)
            parts.append(name or f"{SOURCE_TYPE_MAP[spec.type]['label']} {raw}")
    return " + ".join(parts)


def _make_slug(spec: SourceSpec, name: str, label: str | None = None) -> str:
    if spec.type in ("mdblist", "letterboxd"):
        base = f"{spec.type}-{label or name}"
    elif spec.type == "curated":
        base = f"curated-{spec.ids[0]}"
    else:
        base = f"{spec.type}-{'-'.join(spec.ids[:2])}-{name}"
    return (slugify(base)[:80].strip("-")) or "source"


def prepare_source(spec: SourceSpec, progress: ProgressCallback | None = None) -> PreparedSource:
    """Resolve titles, download their artwork and return a reusable prepared source."""
    stage = "Reading source"

    def report(text: str, fraction: float) -> None:
        if progress:
            progress(text, max(0.0, min(1.0, fraction)))

    report(stage, 0.02)

    source_label: str | None = None
    name = ""
    if spec.type in ("mdblist", "letterboxd"):
        if not os.getenv("TMDB_API_KEY"):
            raise SourceError("TMDB_API_KEY is missing. Add it to .env and restart Facet Studio.")
        if spec.type == "mdblist":
            if not os.getenv("MDBLIST_API_KEY"):
                raise SourceError("MDBLIST_API_KEY is missing. Add it to .env and restart Facet Studio.")
            report("Reading MDBList", 0.06)
            try:
                source_label, titles = fetch_mdblist_items(spec.url or "", spec.fetch_count, sort="score.desc")
            except SystemExit as exc:
                raise SourceError(str(exc).replace("  ✗", "").strip() or "Could not load that MDBList.") from exc
            except Exception as exc:
                raise SourceError(f"Could not load that MDBList: {exc}") from exc
            name = humanize_slug(source_label) if source_label else "MDBList"
        else:
            report("Reading Letterboxd list", 0.06)
            try:
                source_label, titles = fetch_letterboxd_items(spec.url or "", spec.fetch_count)
            except SystemExit as exc:
                raise SourceError(
                    str(exc).replace("  ✗", "").strip() or "Could not load that Letterboxd list."
                ) from exc
            except Exception as exc:
                raise SourceError(f"Could not load that Letterboxd list: {exc}") from exc
            name = humanize_slug(source_label) if source_label else "Letterboxd"
    else:
        if not os.getenv("TMDB_API_KEY"):
            raise SourceError("TMDB_API_KEY is missing. Add it to .env and restart Facet Studio.")
        report("Resolving source name", 0.05)
        name = _source_names(spec) or SOURCE_TYPE_MAP[spec.type]["label"]
        report(f"Fetching titles for {name}", 0.08)
        combined: list[tuple[str, dict[str, Any]]] = []
        seen: set[tuple[str, Any]] = set()
        for target in spec.target_ids():
            try:
                fetched = fetch_titles(target, spec.type, spec.fetch_count, verbose=False)
            except SystemExit as exc:
                raise SourceError(str(exc).replace("  ?", "").replace("  ✗", "").strip()) from exc
            except Exception as exc:
                raise SourceError(f"TMDb lookup failed: {exc}") from exc
            for kind, item in fetched:
                key = (kind, item.get("id"))
                if key in seen or not item.get("id"):
                    continue
                seen.add(key)
                combined.append((kind, item))
        if not combined:
            raise SourceError(
                f"No titles with artwork came back for {name}. Check the ID and type, or try another source."
            )
        combined.sort(key=lambda kt: score_title(kt[1], spec.score_mode), reverse=True)
        titles = combined[: spec.fetch_count]
        if not titles:
            raise SourceError("No titles found for that source.")

    if not titles:
        raise SourceError("No titles found for that source.")

    report(f"Loading artwork for {len(titles)} titles", 0.12)
    landscape_raw: list[Image.Image | None] = [None] * len(titles)
    portrait_raw: list[Image.Image | None] = [None] * len(titles)
    total = len(titles) * 2
    done = 0
    last_report = time.monotonic()

    def fetch_art(kind: str, item: dict[str, Any], prefer_poster: bool) -> Image.Image | None:
        try:
            return resolve_image(kind, item, prefer_poster=prefer_poster)
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=8, thread_name_prefix="facet-art") as pool:
        futures: dict[Any, tuple[int, str]] = {}
        for index, (kind, item) in enumerate(titles):
            futures[pool.submit(fetch_art, kind, item, False)] = (index, "land")
            futures[pool.submit(fetch_art, kind, item, True)] = (index, "port")
        for future in as_completed(futures):
            index, slot = futures[future]
            try:
                image = future.result()
            except Exception:
                image = None
            if slot == "land":
                landscape_raw[index] = image
            else:
                portrait_raw[index] = image
            done += 1
            now = time.monotonic()
            if now - last_report > 0.25 or done == total:
                report(f"Loading artwork {done} / {total}", 0.12 + 0.84 * (done / total))
                last_report = now

    title_rows: list[dict[str, Any]] = []
    t1_landscapes: list[Image.Image] = []
    t2_landscapes: list[dict[str, Any]] = []
    t2_portraits: list[dict[str, Any]] = []
    failed = 0
    for index, (kind, item) in enumerate(titles):
        land = landscape_raw[index]
        port = portrait_raw[index]
        if land is None and port is None:
            failed += 1
        title_rows.append(
            {
                "name": _title_name(item),
                "year": _year_of(item),
                "kind": "tv" if kind == "tv" else "movie",
            }
        )
        if land is not None:
            t1_landscapes.append(land)
            t2_landscapes.append({"id": item["id"], "img": land})
        if port is not None:
            t2_portraits.append({"id": item["id"], "img": port})

    if not t1_landscapes and not t2_portraits:
        raise SourceError(
            "TMDb returned titles, but none of their artwork could be downloaded. Check your connection and try again."
        )

    type_label = SOURCE_TYPE_MAP[spec.type]["label"]
    slug = _make_slug(spec, name, source_label)
    report("Source ready", 0.99)
    return PreparedSource(
        spec=spec,
        token=spec.token,
        name=name,
        type=spec.type,
        type_label=type_label,
        ids=list(spec.ids),
        media=spec.media,
        fetch_count=spec.fetch_count,
        score_mode=spec.score_mode,
        slug=slug,
        titles=title_rows,
        t1_landscapes=t1_landscapes,
        t2_landscapes=t2_landscapes,
        t2_portraits=t2_portraits,
        failed_images=failed,
    )
