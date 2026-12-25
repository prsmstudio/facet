"""Layout engines: T1 (landscape grid) and T2 (mixed portrait/landscape columns)."""

from __future__ import annotations

import math
import random
from collections import OrderedDict
from typing import Any

from PIL import Image

from .config import Preset
from .render import perspective_margins
from .tiles import make_tile

BACKGROUND = (10, 12, 16, 255)


class _TileCache:
    """Cache resized, rounded tiles within one layout pass.

    A perspective wall repeats the same artwork across many tiles at identical
    sizes; caching the expensive crop/resize/round step keeps deep perspective
    previews fast without changing a single pixel.
    """

    def __init__(self, max_pixels: int = 24_000_000) -> None:
        self._max_pixels = max_pixels
        self._pixels = 0
        self._items: OrderedDict[tuple[int, int, int, int], tuple[Image.Image, Image.Image]] = OrderedDict()

    def get(
        self,
        img: Image.Image,
        tw: int,
        th: int,
        radius: int,
        ref_width: int,
        opacity: float,
    ) -> Image.Image:
        r = max(2, int(radius * tw / max(ref_width, 1)))
        key = (id(img), tw, th, r)
        entry = self._items.get(key)
        if entry is None:
            tile = make_tile(img, tw, th, radius, ref_width, 1.0)
            self._items[key] = (img, tile)
            self._pixels += tw * th
            while self._pixels > self._max_pixels and len(self._items) > 1:
                _, (_, old) = self._items.popitem(last=False)
                self._pixels -= old.size[0] * old.size[1]
        else:
            self._items.move_to_end(key)
            tile = entry[1]
        if opacity >= 1.0:
            return tile
        rc, gc, bc, ac = tile.split()
        ac = ac.point(lambda v: int(v * opacity))
        return Image.merge("RGBA", (rc, gc, bc, ac))


class _CyclingPool:
    """Yield unique items first, then cycle through a shuffled fallback list."""

    def __init__(self, unique_items: list[Any], cycle_items: list[Any]):
        self.unique = list(unique_items)
        self.cycle = list(cycle_items)
        self.index = 0

    def pick(self) -> Any | None:
        if self.unique:
            return self.unique.pop(0)
        if not self.cycle:
            return None
        item = self.cycle[self.index % len(self.cycle)]
        self.index += 1
        return item


class _UniqueThenCyclePool:
    """Pick titles not yet placed elsewhere; otherwise cycle through repeats.

    ``placed_ids`` is shared between portrait and landscape pools so a title is
    preferred only once (as either portrait or backdrop) before repeats begin.
    """

    def __init__(self, items: list[dict[str, Any]], placed_ids: set[Any], cycle_items: list[dict[str, Any]] | None = None):
        self.items = list(items)
        self.cycle = list(items if cycle_items is None else cycle_items)
        self.placed = placed_ids
        self.index = 0

    def pick(self) -> dict[str, Any] | None:
        for i, item in enumerate(self.items):
            if item["id"] not in self.placed:
                self.placed.add(item["id"])
                return self.items.pop(i)
        if not self.cycle:
            return None
        item = self.cycle[self.index % len(self.cycle)]
        self.index += 1
        self.placed.add(item["id"])
        return item


def _opacity_and_focal(norm_x: float, norm_y: float, p: Preset) -> tuple[float, bool, bool]:
    depth = max(0.0, min(1.0, norm_x))
    opacity = p.fade_left + (p.fade_right - p.fade_left) * depth
    dist_to_focus = math.hypot(norm_x - p.focus_x, norm_y - p.focus_y)
    is_focal = dist_to_focus <= p.focus_radius
    is_on_screen = (0.0 <= norm_x <= 1.0) and (0.0 <= norm_y <= 1.0)
    return opacity, is_focal, is_on_screen


def _build_t1(
    landscape_imgs: list[Image.Image],
    p: Preset,
    canvas_w: int,
    canvas_h: int,
    scale: float,
) -> tuple[Image.Image, int, int]:
    lw = int(p.landscape_w * scale)
    lh = int(round(lw * 9 / 16))
    gap = int(p.gap * scale)

    base_x = (lw + gap) * 3
    base_y = lh * 2 + gap * 4
    margin_l, margin_r, margin_t, margin_b = perspective_margins(canvas_w, canvas_h, p)
    bleed_left = base_x + margin_l
    bleed_right = base_x + margin_r
    bleed_top = base_y + margin_t
    bleed_bottom = base_y + margin_b
    stagger_x = (lw + gap) // 2
    stagger_y = (lh + gap) // 2

    over_w = canvas_w + bleed_left + bleed_right
    over_h = canvas_h + bleed_top + bleed_bottom
    ox, oy = bleed_left, bleed_top
    canvas = Image.new("RGBA", (over_w, over_h), BACKGROUND)

    if not landscape_imgs:
        return canvas, ox, oy

    cutoff = max(1, int(len(landscape_imgs) * p.priority_cutoff))
    pri_landscapes = landscape_imgs[:cutoff]
    rest_landscapes = landscape_imgs[cutoff:]

    tiles: list[dict[str, Any]] = []

    if p.stagger_axis == "row":
        # Rows aligned horizontally, alternate rows shifted.
        y = -bleed_top + oy
        row_idx = 0
        while y < over_h:
            row_shift = stagger_x if (row_idx % 2 == 1) else 0
            x = -bleed_left + row_shift + ox
            while x < over_w:
                screen_x = x - ox + lw * 0.5
                screen_y = y - oy + lh * 0.5
                opacity, is_focal, is_on_screen = _opacity_and_focal(
                    screen_x / canvas_w, screen_y / canvas_h, p
                )
                tiles.append(
                    {
                        "x": x,
                        "y": y,
                        "w": lw,
                        "h": lh,
                        "opacity": opacity,
                        "is_focal": is_focal,
                        "is_on_screen": is_on_screen,
                    }
                )
                x += lw + gap
            y += lh + gap
            row_idx += 1
    else:
        # Columns aligned vertically, alternate columns shifted.
        columns: list[dict[str, Any]] = []
        x = -bleed_left
        col_idx = 0
        while x < canvas_w + bleed_right:
            columns.append({"x": x, "w": lw, "stagger": col_idx % 2 == 1})
            x += lw + gap
            col_idx += 1

        for col in columns:
            col_x = col["x"] + ox
            col_w = col["w"]
            shift = stagger_y if col["stagger"] else 0
            y = -bleed_top + shift + oy
            while y < over_h:
                th = max(4, int(col_w * 9 / 16))
                screen_x = col_x - ox + col_w * 0.5
                screen_y = y - oy + th * 0.5
                opacity, is_focal, is_on_screen = _opacity_and_focal(
                    screen_x / canvas_w, screen_y / canvas_h, p
                )
                tiles.append(
                    {
                        "x": col_x,
                        "y": y,
                        "w": col_w,
                        "h": th,
                        "opacity": opacity,
                        "is_focal": is_focal,
                        "is_on_screen": is_on_screen,
                    }
                )
                y += th + gap

    # Visible focal tiles first, then the rest of the visible screen, then bleed.
    tiles.sort(key=lambda t: (not t["is_on_screen"], not t["is_focal"]))

    rng = random.Random(p.shuffle_seed)
    repeat_pri = list(pri_landscapes)
    rng.shuffle(repeat_pri)
    repeat_rest = list(rest_landscapes)
    rng.shuffle(repeat_rest)
    if not repeat_rest:
        repeat_rest = list(repeat_pri)

    pri_pool = _CyclingPool(pri_landscapes, repeat_pri)
    rest_pool = _CyclingPool(rest_landscapes, repeat_rest)
    tile_cache = _TileCache()

    for t in tiles:
        pool = pri_pool if t["is_focal"] else rest_pool
        src = pool.pick()
        if src is None:
            continue
        tile = tile_cache.get(
            src, t["w"], t["h"], p.card_radius, p.landscape_w, t["opacity"]
        )
        canvas.paste(tile, (int(t["x"]), int(t["y"])), tile)

    return canvas, ox, oy


def _build_t2(
    portrait_imgs: list[dict[str, Any]],
    landscape_imgs: list[dict[str, Any]],
    p: Preset,
    canvas_w: int,
    canvas_h: int,
    scale: float,
) -> tuple[Image.Image, int, int]:
    lw = int(p.landscape_w * scale)
    lh = int(round(lw * 9 / 16))
    pw = int(p.portrait_w * scale)
    ph = int(round(pw * 3 / 2))
    gap = int(p.gap * scale)

    rng = random.Random(p.shuffle_seed)

    base_x = (lw + gap) * 3
    base_y = max(ph, lh) * 2 + gap * 4
    margin_l, margin_r, margin_t, margin_b = perspective_margins(canvas_w, canvas_h, p)
    bleed_left = base_x + margin_l
    bleed_right = base_x + margin_r
    bleed_top = base_y + margin_t
    bleed_bottom = base_y + margin_b

    columns: list[dict[str, Any]] = []
    x = -bleed_left
    pi = 0
    center_x = canvas_w / 2
    pattern = p.col_pattern or ["L"]
    while x < canvas_w + bleed_right:
        ct = pattern[pi % len(pattern)]
        base_w = lw if ct == "L" else pw

        col_center_x = x + base_w * 0.5
        if p.pov_x != 0:
            norm_dist = (col_center_x - center_x) / (canvas_w / 2)
            scale_factor = 1.0 - (p.pov_x * norm_dist * 0.15)
            cw = int(base_w * max(0.5, min(1.5, scale_factor)))
        else:
            cw = base_w

        columns.append({"x": x, "w": cw, "type": ct})
        x += cw + gap
        pi += 1

    over_w = canvas_w + bleed_left + bleed_right
    over_h = canvas_h + bleed_top + bleed_bottom
    ox, oy = bleed_left, bleed_top
    canvas = Image.new("RGBA", (over_w, over_h), BACKGROUND)

    if not portrait_imgs or not landscape_imgs:
        return canvas, ox, oy

    p_cutoff = max(1, int(len(portrait_imgs) * p.priority_cutoff))
    l_cutoff = max(1, int(len(landscape_imgs) * p.priority_cutoff))
    pri_portraits = portrait_imgs[:p_cutoff]
    rest_portraits = portrait_imgs[p_cutoff:]
    pri_landscapes = landscape_imgs[:l_cutoff]
    rest_landscapes = landscape_imgs[l_cutoff:]

    tiles: list[dict[str, Any]] = []

    for col_i, col in enumerate(columns):
        col_x = col["x"] + ox
        col_type = col["type"]
        col_w = col["w"]

        screen_x = col["x"] + col_w * 0.5
        norm_x = screen_x / canvas_w
        depth = max(0.0, min(1.0, norm_x))
        opacity = p.fade_left + (p.fade_right - p.fade_left) * depth

        stagger_y = int(ph * p.col_stagger) if col_i % 2 == 1 else 0
        y = -bleed_top + stagger_y + oy

        while y < over_h:
            flip = rng.random() < p.random_aspect_chance
            tile_type = ("P" if col_type == "L" else "L") if flip else col_type

            tw = col_w
            th = max(4, int(tw * 3 / 2)) if tile_type == "P" else max(4, int(tw * 9 / 16))

            screen_y = y - oy + th * 0.5
            norm_y = screen_y / canvas_h

            dist_to_focus = math.hypot(norm_x - p.focus_x, norm_y - p.focus_y)
            is_focal = dist_to_focus <= p.focus_radius
            is_on_screen = (0.0 <= norm_x <= 1.0) and (0.0 <= norm_y <= 1.0)

            tiles.append(
                {
                    "x": col_x,
                    "y": y,
                    "w": tw,
                    "h": th,
                    "type": tile_type,
                    "is_focal": is_focal,
                    "is_on_screen": is_on_screen,
                    "opacity": opacity,
                }
            )
            y += th + gap

    tiles.sort(key=lambda t: (not t["is_on_screen"], not t["is_focal"]))

    placed_ids: set[Any] = set()
    pri_port_pool = _UniqueThenCyclePool(pri_portraits, placed_ids, pri_portraits)
    rest_port_pool = _UniqueThenCyclePool(
        rest_portraits, placed_ids, rest_portraits or pri_portraits
    )
    pri_land_pool = _UniqueThenCyclePool(pri_landscapes, placed_ids, pri_landscapes)
    rest_land_pool = _UniqueThenCyclePool(
        rest_landscapes, placed_ids, rest_landscapes or pri_landscapes
    )

    tile_cache = _TileCache()
    for t in tiles:
        if t["type"] == "L":
            pool = pri_land_pool if t["is_focal"] else rest_land_pool
        else:
            pool = pri_port_pool if t["is_focal"] else rest_port_pool

        src = pool.pick()
        if src is None:
            continue
        tile = tile_cache.get(
            src["img"], t["w"], t["h"], p.card_radius, p.landscape_w, t["opacity"]
        )
        canvas.paste(tile, (int(t["x"]), int(t["y"])), tile)

    return canvas, ox, oy


def build_layout(
    landscape_imgs: list[Any],
    portrait_imgs: list[dict[str, Any]] | None,
    p: Preset,
    canvas_w: int,
    canvas_h: int,
    scale: float,
) -> tuple[Image.Image, int, int]:
    """Build the oversized tile canvas for the preset's layout."""
    if p.layout == "t1":
        return _build_t1(landscape_imgs, p, canvas_w, canvas_h, scale)
    if portrait_imgs is None:
        raise ValueError("T2 layout requires portrait_imgs")
    return _build_t2(portrait_imgs, landscape_imgs, p, canvas_w, canvas_h, scale)
