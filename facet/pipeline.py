"""End-to-end render pipeline: titles -> images -> layout -> warp -> DOF -> gradient -> save."""

from __future__ import annotations

import os
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from PIL import Image

from .config import RESOLUTIONS, Preset
from .layout import build_layout
from .paths import default_collections_dir
from .render import apply_dof, apply_gradient, perspective_warp, save_image
from .scoring import score_title
from .sources.images import resolve_image
from .sources.letterboxd import fetch_letterboxd_items, parse_letterboxd_url
from .sources.mdblist import fetch_mdblist_items, parse_mdblist_url
from .sources.tmdb import fetch_label, fetch_titles, normalize_id_type, resolve_entity_name


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


_CATEGORY_SUBFOLDERS = {
    "network": "networks",
    "company": "companies",
    "provider": "providers",
    "genre": "genres",
    "keyword": "keywords",
    "collection": "collections",
    "person": "people",
    "director": "directors",
}


def url_list_source(url: str) -> str:
    """Return ``"letterboxd"`` or ``"mdblist"`` for an imported list URL/shorthand."""
    text = (url or "").strip()
    if "letterboxd.com" in text.lower() or re.match(r"^[^/\s]+/list/[^/\s]+/?$", text):
        parse_letterboxd_url(text)
        return "letterboxd"
    parse_mdblist_url(text)
    return "mdblist"


def output_dir_for(
    tmdb_ids: list[str] | None,
    id_type: str | None,
    collections_dir: str | Path | None = None,
    output_override: str | Path | None = None,
    mdblist_label: str | None = None,
    letterboxd_label: str | None = None,
) -> Path:
    """Resolve the final backdrops directory.

    Priority:
      1. explicit ``output_override`` (``--output``)
      2. MDBList -> ``collections/mdblist/<label>/backdrops``
      3. Letterboxd -> ``collections/letterboxd/<label>/backdrops``
      4. Curated -> ``collections/curated/<keyword>/backdrops``
      5. Entity -> ``collections/<category>/<id[-suffix]>-<slug>/backdrops``
    """
    if output_override:
        return Path(output_override)
    base = Path(collections_dir) if collections_dir is not None else default_collections_dir()

    if mdblist_label:
        return base / "mdblist" / slugify(mdblist_label) / "backdrops"
    if letterboxd_label:
        return base / "letterboxd" / slugify(letterboxd_label) / "backdrops"

    if not tmdb_ids:
        raise ValueError("tmdb_ids are required unless a list URL or --output is used")

    id_type_norm = normalize_id_type(id_type)
    raw_id = str(tmdb_ids[0])

    if id_type_norm == "curated":
        brand = raw_id.lower().replace("_", "-")
        return base / "curated" / brand / "backdrops"

    subfolder = _CATEGORY_SUBFOLDERS.get(id_type_norm, "genres")
    name = resolve_entity_name(raw_id, id_type_norm)
    slug = slugify(name) if name else "unknown"
    return base / subfolder / f"{raw_id}-{slug}" / "backdrops"


def _spatial_priority_sort(
    imgs: list[dict[str, Any]], cutoff_fraction: float, rng: random.Random
) -> list[dict[str, Any]]:
    cutoff = max(1, int(len(imgs) * cutoff_fraction))
    pri = imgs[:cutoff]
    rest = imgs[cutoff:]
    rng.shuffle(rest)
    return pri + rest


def compose_image(
    landscape_imgs: list[Any],
    portrait_imgs: list[dict[str, Any]] | None,
    preset: Preset,
    width: int,
    height: int,
    scale: float,
    *,
    show_gradient: bool = True,
    accent_override: list[int] | tuple[int, int, int] | None = None,
) -> Image.Image:
    """Compose one finished frame from already-loaded artwork.

    Shared by the CLI pipeline, Studio draft previews and final renders so every
    surface uses the exact same layout, warp, DOF and light treatment.
    """
    if preset.layout == "t1":
        over, ox, oy = build_layout(list(landscape_imgs), None, preset, width, height, scale)
    else:
        def as_cards(items: Iterable[Any]) -> list[dict[str, Any]]:
            cards: list[dict[str, Any]] = []
            for index, entry in enumerate(items):
                if isinstance(entry, dict) and "img" in entry:
                    cards.append(entry)
                else:
                    cards.append({"id": f"card-{index}", "img": entry})
            return cards

        land_src = as_cards(landscape_imgs)
        port_src = as_cards(portrait_imgs or [])
        if not port_src:
            port_src = [dict(card) for card in land_src]
        if not land_src:
            land_src = [dict(card) for card in port_src]
        rng = random.Random(preset.shuffle_seed)
        # Keep the original order: portraits are shuffled first, then landscapes.
        port = _spatial_priority_sort(port_src, preset.priority_cutoff, rng)
        land = _spatial_priority_sort(land_src, preset.priority_cutoff, rng)
        over, ox, oy = build_layout(land, port or None, preset, width, height, scale)

    warped = perspective_warp(over, ox, oy, width, height, preset)
    dof = apply_dof(warped, preset, scale=scale)
    accent = preset.resolved_accent(accent_override)
    return apply_gradient(dof, accent, show_gradient)


def render_preset(
    tmdb_ids: list[str] | None,
    id_type: str | None,
    list_url: str | None,
    preset: Preset,
    *,
    sort: str = "score.desc",
    output: str | Path | None = None,
    collections_dir: str | Path | None = None,
    show_gradient: bool = True,
    fmt: str | None = None,
    resolution: str = "both",
    accent_override: list[int] | tuple[int, int, int] | None = None,
) -> list[Path]:
    """Render all requested resolutions for one preset. Returns saved file paths.

    ``list_url`` accepts either a public Letterboxd list URL or an MDBList URL
    (or ``username/list-slug`` shorthand), and takes precedence over entity IDs.
    """
    if not os.getenv("TMDB_API_KEY"):
        raise SystemExit("  ✗  TMDB_API_KEY is missing (add it to .env).")
    if not list_url and (not tmdb_ids or not id_type):
        raise SystemExit("  ✗  Provide --url OR --id + --type")

    id_type_norm = normalize_id_type(id_type)
    titles: list[tuple[str, dict[str, Any]]]
    list_label: str | None = None

    if list_url:
        try:
            list_source = url_list_source(list_url)
        except ValueError as exc:
            raise SystemExit(f"  ✗  {exc}") from exc
        if list_source == "letterboxd":
            list_label, titles = fetch_letterboxd_items(
                list_url, preset.fetch_count, sort=sort
            )
            out_dir = output_dir_for(
                None, None, collections_dir, output, letterboxd_label=list_label
            )
            print(
                f"  Mode   : Letterboxd\n  URL    : {list_url}\n"
                f"  Output : {out_dir.resolve()}\n"
            )
        else:
            if not os.getenv("MDBLIST_API_KEY"):
                raise SystemExit("  ✗  MDBLIST_API_KEY is missing (add it to .env).")
            list_label, titles = fetch_mdblist_items(list_url, preset.fetch_count, sort=sort)
            out_dir = output_dir_for(
                None, None, collections_dir, output, mdblist_label=list_label
            )
            print(
                f"  Mode   : MDBList\n  URL    : {list_url}\n"
                f"  Output : {out_dir.resolve()}\n"
            )
        if not titles:
            raise SystemExit("  No titles found.")
    else:
        labels = [fetch_label(tid, id_type_norm) for tid in (tmdb_ids or [])]
        label = "_".join(labels)
        out_dir = output_dir_for(tmdb_ids, id_type_norm, collections_dir, output)
        print(f"\n  IDs    : {tmdb_ids}  ({id_type_norm})")
        print(f"  Label  : {label}")
        print(f"  Preset : {preset.name} ({preset.layout})")
        print(f"  Output : {out_dir.resolve()}\n")
        print("Fetching titles…")
        combined: list[tuple[str, dict[str, Any]]] = []
        seen: set[tuple[str, Any]] = set()
        for tid in tmdb_ids or []:
            for kind, item in fetch_titles(tid, id_type_norm, preset.fetch_count):
                key = (kind, item["id"])
                if key not in seen:
                    seen.add(key)
                    combined.append((kind, item))
        titles = sorted(
            combined,
            key=lambda ki: score_title(ki[1], preset.score_mode),
            reverse=True,
        )[: preset.fetch_count]
        if not titles:
            raise SystemExit("  No titles found.")
        print(f"  Found {len(titles)} titles.\n")

    print("Downloading images…")
    fail_n = 0
    landscape_imgs: list[Any] = []
    portrait_imgs: list[dict[str, Any]] = []

    if preset.layout == "t1":
        for i, (kind, item) in enumerate(titles):
            name = item.get("name") or item.get("title") or str(item["id"])
            sys.stdout.write(f"  [{i + 1:02d}/{len(titles)}]  {name[:52]:<52}\r")
            sys.stdout.flush()
            land = resolve_image(kind, item, prefer_poster=False)
            if land:
                landscape_imgs.append(land)
            else:
                fail_n += 1
        print(f"\n  {len(landscape_imgs)} landscape images fetched,  {fail_n} failed\n")
        if not landscape_imgs:
            raise SystemExit("  No images downloaded.")
    else:
        for i, (kind, item) in enumerate(titles):
            name = item.get("name") or item.get("title") or str(item["id"])
            sys.stdout.write(f"  [{i + 1:02d}/{len(titles)}]  {name[:52]:<52}\r")
            sys.stdout.flush()
            land = resolve_image(kind, item, prefer_poster=False)
            port = resolve_image(kind, item, prefer_poster=True)
            if land:
                landscape_imgs.append({"id": item["id"], "img": land})
            if port:
                portrait_imgs.append({"id": item["id"], "img": port})
            if not land and not port:
                fail_n += 1
        print(
            f"\n  {len(landscape_imgs)} landscape,  {len(portrait_imgs)} portrait,  {fail_n} failed\n"
        )
        if not landscape_imgs and not portrait_imgs:
            raise SystemExit("  No images downloaded.")

    ext = (fmt or preset.image_ext or "jpg").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    if ext not in ("jpg", "png"):
        raise SystemExit(f"  ✗  Unsupported format: {ext}")

    if resolution == "both":
        res_order: Iterable[str] = ("4k", "1080p")
    elif resolution in RESOLUTIONS:
        res_order = (resolution,)
    else:
        raise SystemExit(f"  ✗  Unknown resolution: {resolution}")

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for res_name in res_order:
        w, h, scale = RESOLUTIONS[res_name]
        label = "4K" if res_name == "4k" else "1080p"
        print(f"Compositing {label} ({w}×{h})…")
        final = compose_image(
            landscape_imgs,
            portrait_imgs or None,
            preset,
            w,
            h,
            scale,
            show_gradient=show_gradient,
            accent_override=accent_override,
        )
        path = out_dir / f"{preset.output_stem}_{res_name}.{ext}"
        saved.append(save_image(final, path, quality=preset.jpeg_quality))

    print(f"\n  ✓ Facet '{preset.name}' backdrops saved to: {out_dir}")
    return saved
