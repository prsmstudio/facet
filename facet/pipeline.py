"""End-to-end render pipeline: titles -> images -> layout -> warp -> DOF -> gradient -> save."""

from __future__ import annotations

import os
import random
import re
import sys
from pathlib import Path
from typing import Any, Iterable

from .config import RESOLUTIONS, Preset
from .layout import build_layout
from .paths import default_collections_dir
from .render import apply_dof, apply_gradient, perspective_warp, save_image
from .scoring import score_title
from .sources.images import resolve_image
from .sources.mdblist import fetch_mdblist_items
from .sources.tmdb import fetch_label, fetch_titles, normalize_id_type, resolve_entity_name


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


_CATEGORY_SUBFOLDERS = {
    "network": "networks",
    "company": "companies",
    "provider": "providers",
    "genre": "genres",
}


def output_dir_for(
    tmdb_ids: list[str] | None,
    id_type: str | None,
    collections_dir: str | Path | None = None,
    output_override: str | Path | None = None,
    mdblist_label: str | None = None,
) -> Path:
    """Resolve the final backdrops directory.

    Priority:
      1. explicit ``output_override`` (``--output``)
      2. MDBList -> ``collections/mdblist/<label>/backdrops``
      3. Curated -> ``collections/curated/<keyword>/backdrops``
      4. Entity -> ``collections/<category>/<id[-suffix]>-<slug>/backdrops``
    """
    if output_override:
        return Path(output_override)
    base = Path(collections_dir) if collections_dir is not None else default_collections_dir()

    if mdblist_label:
        return base / "mdblist" / slugify(mdblist_label) / "backdrops"

    if not tmdb_ids:
        raise ValueError("tmdb_ids are required unless MDBList or --output is used")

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


def render_preset(
    tmdb_ids: list[str] | None,
    id_type: str | None,
    mdblist_url: str | None,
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
    """Render all requested resolutions for one preset. Returns saved file paths."""
    if not os.getenv("TMDB_API_KEY"):
        raise SystemExit("  ✗  TMDB_API_KEY is missing (add it to .env).")
    if mdblist_url and not os.getenv("MDBLIST_API_KEY"):
        raise SystemExit("  ✗  MDBLIST_API_KEY is missing (add it to .env).")
    if not mdblist_url and (not tmdb_ids or not id_type):
        raise SystemExit("  ✗  Provide --url OR --id + --type")

    id_type_norm = normalize_id_type(id_type)
    titles: list[tuple[str, dict[str, Any]]]
    mdblist_label: str | None = None

    if mdblist_url:
        mdblist_label, titles = fetch_mdblist_items(mdblist_url, preset.fetch_count, sort=sort)
        out_dir = output_dir_for(
            None, None, collections_dir, output, mdblist_label=mdblist_label
        )
        print(f"  Mode   : MDBList\n  URL    : {mdblist_url}\n  Output : {out_dir.resolve()}\n")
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
        if not portrait_imgs:
            portrait_imgs = landscape_imgs[:]
        if not landscape_imgs:
            landscape_imgs = portrait_imgs[:]

        rng = random.Random(preset.shuffle_seed)
        portrait_imgs = _spatial_priority_sort(portrait_imgs, preset.priority_cutoff, rng)
        landscape_imgs = _spatial_priority_sort(landscape_imgs, preset.priority_cutoff, rng)

    accent = preset.resolved_accent(accent_override)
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
        over, ox, oy = build_layout(
            landscape_imgs,
            portrait_imgs or None,
            preset,
            w,
            h,
            scale,
        )
        warped = perspective_warp(over, ox, oy, w, h, preset)
        dof = apply_dof(warped, preset, scale=scale)
        final = apply_gradient(dof, accent, show_gradient)
        path = out_dir / f"{preset.output_stem}_{res_name}.{ext}"
        saved.append(save_image(final, path, quality=preset.jpeg_quality))

    print(f"\n  ✓ Facet '{preset.name}' backdrops saved to: {out_dir}")
    return saved
