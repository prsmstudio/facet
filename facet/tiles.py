"""Tile rendering helpers."""

from __future__ import annotations

from PIL import Image, ImageDraw


def rounded_mask(w: int, h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    return mask


def make_tile(
    img: Image.Image,
    tw: int,
    th: int,
    radius: int,
    ref_width: int,
    opacity: float = 1.0,
) -> Image.Image:
    """Center-crop ``img`` to the target aspect ratio, resize, round corners, apply opacity."""
    iw, ih = img.size
    target_ratio = tw / th
    source_ratio = iw / ih
    if source_ratio > target_ratio:
        nw = int(ih * target_ratio)
        img = img.crop(((iw - nw) // 2, 0, (iw - nw) // 2 + nw, ih))
    else:
        nh = int(iw / target_ratio)
        img = img.crop((0, (ih - nh) // 2, iw, (ih - nh) // 2 + nh))
    img = img.resize((tw, th), Image.LANCZOS)

    r = max(2, int(radius * tw / max(ref_width, 1)))
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    out.paste(img, mask=rounded_mask(tw, th, r))
    if opacity < 1.0:
        rc, gc, bc, ac = out.split()
        ac = ac.point(lambda v: int(v * opacity))
        out = Image.merge("RGBA", (rc, gc, bc, ac))
    return out
