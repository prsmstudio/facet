"""Build the machine-readable Facet catalog from the collections tree."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

# Any ``<variant>_<resolution>.<ext>`` file inside a ``backdrops/`` directory is
# indexed, so custom presets (with their own output stem) work without code changes.
BACKDROP_RE = re.compile(r"^(.+?)_(1080p|4k)\.(jpe?g|png|webp)$", re.IGNORECASE)
VARIANT_ORDER = ["t1", "t1_flat", "t2", "t2_flat"]
RESOLUTION_ORDER = ["4k", "1080p"]
ITEM_ID_RE = re.compile(r"^(\d+)(?:-(movies|tv))?-(.+)$")

CATEGORY_TYPE = {
    "networks": "network",
    "providers": "provider",
    "companies": "company",
    "genres": "genre",
    "keywords": "keyword",
    "collections": "collection",
    "people": "person",
    "directors": "director",
    "curated": "curated",
    "mdblist": "mdblist",
    "letterboxd": "letterboxd",
}

CATEGORY_ORDER = [
    "networks",
    "providers",
    "companies",
    "genres",
    "keywords",
    "collections",
    "people",
    "directors",
    "curated",
    "mdblist",
    "letterboxd",
]

CURATED_NAMES = {
    "trending": "Trending",
    "popular": "Popular",
    "top-rated": "Top Rated",
    "upcoming": "Upcoming",
}

_PRETTY_WORDS = {
    "hbo": "HBO",
    "bbc": "BBC",
    "itv": "ITV",
    "mtv": "MTV",
    "amc": "AMC",
    "fx": "FX",
    "cbs": "CBS",
    "nbc": "NBC",
    "abc": "ABC",
    "us": "US",
    "uk": "UK",
    "tv": "TV",
    "dc": "DC",
    "a24": "A24",
    "imax": "IMAX",
    "espn": "ESPN",
    "nfl": "NFL",
    "nba": "NBA",
}


def humanize_slug(slug: str) -> str:
    words = re.split(r"[-_]+", slug.strip())
    out: list[str] = []
    for word in words:
        if not word:
            continue
        lower = word.lower()
        if lower in _PRETTY_WORDS:
            out.append(_PRETTY_WORDS[lower])
        elif word.isdigit():
            out.append(word)
        else:
            out.append(word.capitalize())
    return " ".join(out) or slug


def _category_sort_key(directory: Path) -> tuple[int, str]:
    name = directory.name.lower()
    rank = CATEGORY_ORDER.index(name) if name in CATEGORY_ORDER else len(CATEGORY_ORDER)
    return rank, name


def _asset_version(path: Path) -> str:
    """Short content hash used to bust browser/CDN caches when an asset is re-rendered."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()[:8]


def _url(
    base_url: str,
    collections_dir: Path,
    path: Path,
    tracked: dict[Path, str] | None = None,
) -> str:
    rel = path.relative_to(collections_dir).as_posix()
    version = ""
    if tracked is not None:
        version = tracked.get(path.resolve(), "")
    if not version:
        version = _asset_version(path)
    return f"{base_url}/{quote(rel, safe='/')}?v={version[:8]}"


def _tracked_files(collections_dir: Path) -> dict[Path, str] | None:
    """Return resolved git-tracked paths mapped to blob IDs, or ``None`` outside git.

    Paths whose worktree content differs from the index map to ``""`` so callers
    hash the actual bytes instead of reusing a stale blob ID.
    """
    try:
        top = subprocess.run(
            ["git", "-C", str(collections_dir), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        ).stdout.strip()
        if not top:
            return None
        listing = subprocess.run(
            ["git", "-C", str(collections_dir), "ls-files", "-s", "-z", "--full-name", "--", "."],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        dirty = subprocess.run(
            ["git", "-C", str(collections_dir), "ls-files", "-m", "-z", "--full-name", "--", "."],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    root = Path(top).resolve()
    dirty_paths = {
        (root / rel.decode("utf-8", errors="replace")).resolve()
        for rel in dirty.split(b"\0")
        if rel
    }
    tracked: dict[Path, str] = {}
    for entry in listing.split(b"\0"):
        if not entry or b"\t" not in entry:
            continue
        meta, rel = entry.split(b"\t", 1)
        parts = meta.split()
        if len(parts) < 2 or not rel:
            continue
        resolved = (root / rel.decode("utf-8", errors="replace")).resolve()
        tracked[resolved] = "" if resolved in dirty_paths else parts[1].decode()
    return tracked


def _sorted_files(directory: Path, tracked: dict[Path, str] | None = None) -> list[Path]:
    files = (p for p in directory.rglob("*") if p.is_file())
    if tracked is not None:
        files = (p for p in files if p.resolve() in tracked)
    return sorted(files, key=lambda p: p.name.lower())


def _parse_item_dir(category: str, item_dir: Path) -> dict[str, Any]:
    raw_name = item_dir.name
    tmdb_id: int | None = None
    media: str | None = None

    if category == "curated":
        slug = raw_name
        name = CURATED_NAMES.get(raw_name.lower(), humanize_slug(raw_name))
    elif category in ("mdblist", "letterboxd"):
        slug = raw_name
        name = humanize_slug(raw_name)
    else:
        slug = raw_name
        match = ITEM_ID_RE.match(raw_name)
        if match:
            tmdb_id = int(match.group(1))
            media = match.group(2)
            slug = match.group(3)
        else:
            fallback = re.match(r"^(\d+)-(.+)$", raw_name)
            if fallback:
                tmdb_id = int(fallback.group(1))
                slug = fallback.group(2)
        name = humanize_slug(slug)

    entry: dict[str, Any] = {
        "id": raw_name,
        "category": category,
        "type": CATEGORY_TYPE.get(category, category.rstrip("s")),
        "tmdb_id": tmdb_id,
        "slug": slug,
        "name": name,
    }
    if media:
        entry["media"] = media
    return entry


def build_catalog(
    collections_dir: str | Path, base_url: str, *, tracked_only: bool = False
) -> dict[str, Any]:
    collections_dir = Path(collections_dir)
    if not collections_dir.is_dir():
        raise FileNotFoundError(f"Collections directory not found: {collections_dir}")
    base = base_url.rstrip("/")
    tracked: dict[Path, str] | None = None
    if tracked_only:
        tracked = _tracked_files(collections_dir)
        if tracked is None:
            raise RuntimeError(
                "tracked_only requires the collections directory to be inside a git repository"
            )

    def is_indexed(path: Path) -> bool:
        return tracked is None or path.resolve() in tracked

    items: list[dict[str, Any]] = []
    categories = sorted(
        (d for d in collections_dir.iterdir() if d.is_dir()), key=_category_sort_key
    )

    for cat_dir in categories:
        category = cat_dir.name
        item_dirs = sorted(
            (d for d in cat_dir.iterdir() if d.is_dir()), key=lambda d: d.name.lower()
        )
        for item_dir in item_dirs:
            entry = _parse_item_dir(category, item_dir)

            backdrops: dict[str, dict[str, str]] = {}
            bdir = item_dir / "backdrops"
            if bdir.is_dir():
                for f in sorted(bdir.iterdir(), key=lambda p: p.name.lower()):
                    if not f.is_file() or not is_indexed(f):
                        continue
                    match = BACKDROP_RE.match(f.name)
                    if not match:
                        continue
                    variant = match.group(1).lower()
                    resolution = match.group(2).lower()
                    backdrops.setdefault(variant, {})[resolution] = _url(
                        base, collections_dir, f, tracked
                    )
            if backdrops:
                def _variant_key(name: str) -> tuple[int, str]:
                    rank = VARIANT_ORDER.index(name) if name in VARIANT_ORDER else len(VARIANT_ORDER)
                    return rank, name

                backdrops = {
                    variant: {
                        res: res_map[res]
                        for res in RESOLUTION_ORDER
                        if res in res_map
                    }
                    | {res: url for res, url in res_map.items() if res not in RESOLUTION_ORDER}
                    for variant, res_map in sorted(
                        backdrops.items(), key=lambda kv: _variant_key(kv[0])
                    )
                }
            logos: dict[str, list[str]] = {}
            ldir = item_dir / "logos"
            if ldir.is_dir():
                for child in sorted(ldir.iterdir(), key=lambda p: p.name.lower()):
                    if child.is_dir():
                        urls = [
                            _url(base, collections_dir, f, tracked)
                            for f in _sorted_files(child, tracked)
                        ]
                        if urls:
                            logos[child.name] = urls
                    elif child.is_file() and is_indexed(child):
                        logos.setdefault("default", []).append(
                            _url(base, collections_dir, child, tracked)
                        )

            cards: dict[str, list[str]] = {}
            cdir = item_dir / "cards"
            if cdir.is_dir():
                for child in sorted(cdir.iterdir(), key=lambda p: p.name.lower()):
                    if child.is_dir():
                        urls = [
                            _url(base, collections_dir, f, tracked)
                            for f in _sorted_files(child, tracked)
                        ]
                        if urls:
                            cards[child.name] = urls
                    elif child.is_file() and is_indexed(child):
                        cards.setdefault("default", []).append(
                            _url(base, collections_dir, child, tracked)
                        )

            if not backdrops and not logos and not cards:
                continue

            entry["assets"] = {
                "backdrops": backdrops,
                "logos": logos,
                "cards": cards,
            }
            items.append(entry)

    by_category = Counter(item["category"] for item in items)
    extra_categories = sorted(c for c in by_category if c not in CATEGORY_ORDER)
    ordered_categories = [
        cat for cat in [*CATEGORY_ORDER, *extra_categories] if by_category.get(cat)
    ]

    backdrop_count = sum(
        len(variants) for item in items for variants in item["assets"]["backdrops"].values()
    )
    logo_count = sum(
        len(urls) for item in items for urls in item["assets"]["logos"].values()
    )
    card_count = sum(
        len(urls) for item in items for urls in item["assets"]["cards"].values()
    )

    catalog: dict[str, Any] = {
        "name": "Facet Catalog",
        "studio": "PRSM Studio",
        "schema_version": 1,
        "base_url": base,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "counts": {
            "items": len(items),
            "by_category": {cat: by_category[cat] for cat in ordered_categories},
            "backdrops": backdrop_count,
            "logos": logo_count,
            "cards": card_count,
        },
        "items": items,
    }
    return catalog


def write_catalog(
    catalog: dict[str, Any],
    out_path: str | Path,
    site_dir: str | Path | None = None,
) -> list[Path]:
    text = json.dumps(catalog, indent=2, ensure_ascii=False) + "\n"
    paths: list[Path] = []
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    paths.append(out_path)
    if site_dir:
        site_path = Path(site_dir) / "catalog.json"
        site_path.parent.mkdir(parents=True, exist_ok=True)
        site_path.write_text(text, encoding="utf-8")
        paths.append(site_path)
    return paths
