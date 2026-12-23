"""Post-processing: perspective warp, depth-of-field blur, gradient overlay, saving."""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .config import Preset


def perspective_warp(
    oversized: Image.Image,
    ox: int,
    oy: int,
    out_w: int,
    out_h: int,
    p: Preset,
) -> Image.Image:
    """Crop the oversized canvas, applying either a homography or flat tilt/pan."""
    if p.pov_x == 0.0 and p.pov_y == 0.0:
        # Flat mode: optional pan (OFFSET_X/Y at 1080p) and rotation (TILT_DEG).
        scale = out_w / 1920.0
        off_x = int(p.offset_x * scale)
        off_y = int(p.offset_y * scale)
        shifted_ox = ox - off_x
        shifted_oy = oy - off_y

        if p.tilt_deg != 0:
            center_x = shifted_ox + out_w / 2
            center_y = shifted_oy + out_h / 2
            rotated = oversized.rotate(
                -p.tilt_deg, resample=Image.BICUBIC, center=(center_x, center_y)
            )
            return rotated.crop(
                (shifted_ox, shifted_oy, shifted_ox + out_w, shifted_oy + out_h)
            )
        return oversized.crop(
            (shifted_ox, shifted_oy, shifted_ox + out_w, shifted_oy + out_h)
        )

    tl_x, tl_y = 0.0, 0.0
    tr_x, tr_y = float(out_w), 0.0
    br_x, br_y = float(out_w), float(out_h)
    bl_x, bl_y = 0.0, float(out_h)

    if p.pov_x > 0:
        inset_y = (out_h * p.warp_strength * abs(p.pov_x)) / 2
        tl_y += inset_y
        bl_y -= inset_y
    elif p.pov_x < 0:
        inset_y = (out_h * p.warp_strength * abs(p.pov_x)) / 2
        tr_y += inset_y
        br_y -= inset_y

    if p.pov_y > 0:
        inset_x = (out_w * p.warp_strength * abs(p.pov_y)) / 2
        tl_x += inset_x
        tr_x -= inset_x
    elif p.pov_y < 0:
        inset_x = (out_w * p.warp_strength * abs(p.pov_y)) / 2
        bl_x += inset_x
        br_x -= inset_x

    src = [
        (ox, oy),
        (ox + out_w, oy),
        (ox + out_w, oy + out_h),
        (ox, oy + out_h),
    ]
    dst = [
        (tl_x, tl_y),
        (tr_x, tr_y),
        (br_x, br_y),
        (bl_x, bl_y),
    ]

    A: list[list[float]] = []
    b: list[float] = []
    for (sx, sy), (dx, dy) in zip(src, dst):
        A.append([dx, dy, 1, 0, 0, 0, -sx * dx, -sx * dy])
        b.append(sx)
        A.append([0, 0, 0, dx, dy, 1, -sy * dx, -sy * dy])
        b.append(sy)

    try:
        coeffs = np.linalg.solve(
            np.array(A, dtype=np.float64), np.array(b, dtype=np.float64)
        )
        return oversized.transform(
            (out_w, out_h), Image.PERSPECTIVE, tuple(coeffs), resample=Image.BICUBIC
        )
    except Exception:
        return oversized.crop((ox, oy, ox + out_w, oy + out_h))


def apply_dof(image: Image.Image, p: Preset, scale: float = 1.0) -> Image.Image:
    """Radial depth-of-field blur around (dof_focus_x, dof_focus_y)."""
    if p.dof_blur_max <= 0:
        return image

    w, h = image.size
    fx = p.dof_focus_x * w
    fy = p.dof_focus_y * h
    diag = math.hypot(w, h)

    xs = np.linspace(0, w - 1, w, dtype=np.float32)
    ys = np.linspace(0, h - 1, h, dtype=np.float32)
    xg, yg = np.meshgrid(xs, ys)
    dist_map = np.sqrt((xg - fx) ** 2 + (yg - fy) ** 2) / diag
    blur_map = np.clip(dist_map ** p.dof_falloff, 0.0, 1.0)

    N = 5
    max_r = p.dof_blur_max * scale
    layers = [
        image
        if (i / N) * max_r < 0.5
        else image.filter(ImageFilter.GaussianBlur(radius=(i / N) * max_r))
        for i in range(N + 1)
    ]

    arrs = [np.array(layer, dtype=np.float32) for layer in layers]
    out = np.zeros_like(arrs[0])

    for i in range(N):
        lo = i / N
        hi = (i + 1) / N
        in_ = (blur_map >= lo) & (blur_map < hi)
        t = ((blur_map - lo) / (hi - lo + 1e-9))[in_]
        out[in_] = arrs[i][in_] * (1 - t[:, None]) + arrs[i + 1][in_] * t[:, None]

    out[blur_map >= (N - 1) / N] = arrs[N][blur_map >= (N - 1) / N]
    return Image.fromarray(out.clip(0, 255).astype(np.uint8), image.mode)


def apply_gradient(
    canvas: Image.Image,
    accent: tuple[int, int, int],
    show_gradient: bool = True,
) -> Image.Image:
    """Left dark fade + bottom dark fade + top-right accent glow."""
    if not show_gradient:
        return canvas
    w, h = canvas.size
    ar, ag, ab = accent

    def grad_left(gw: int, gh: int) -> Image.Image:
        img = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
        px = img.load()
        for x in range(int(gw * 0.65)):
            t = 1.0 - x / (gw * 0.65)
            a = int(240 * (t ** 1.4))
            if a:
                for y in range(gh):
                    px[x, y] = (6, 8, 12, a)
        return img

    def grad_bottom(gw: int, gh: int) -> Image.Image:
        img = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
        px = img.load()
        for y in range(gh):
            t = max(0.0, (y - gh * 0.55) / (gh * 0.45))
            a = int(215 * (t ** 1.3))
            if a:
                for x in range(gw):
                    px[x, y] = (6, 8, 12, a)
        return img

    def accent_glow(gw: int, gh: int) -> Image.Image:
        img = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
        dw = ImageDraw.Draw(img)
        for i in range(18):
            t = i / 18
            rr = int(math.hypot(gw, gh) * (0.05 + 0.38 * t))
            aa = int(14 * (1 - t) ** 2.2)
            if aa:
                dw.ellipse([gw - rr, -rr, gw + rr, rr], fill=(ar, ag, ab, aa))
        return img

    left_side = grad_left(w // 4, h // 4).resize((w, h), Image.BILINEAR)
    bottom_side = grad_bottom(w // 4, h // 4).resize((w, h), Image.BILINEAR)

    result = Image.alpha_composite(canvas, left_side)
    result = Image.alpha_composite(result, bottom_side)
    result = Image.alpha_composite(result, accent_glow(w, h))
    return result


def save_image(
    canvas: Image.Image,
    path: str | Path,
    fmt: str | None = None,
    quality: int = 95,
) -> Path:
    """Save an RGBA canvas as JPEG or PNG (RGB). Returns the saved path."""
    path = Path(path)
    ext = (fmt or path.suffix.lstrip(".") or "jpg").lower().lstrip(".")
    if ext == "jpeg":
        ext = "jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    final = canvas.convert("RGB")
    if ext == "jpg":
        final.save(path, "JPEG", quality=quality, optimize=True)
    elif ext == "png":
        final.save(path, "PNG", optimize=True)
    else:
        raise ValueError(f"Unsupported output format: {ext!r}")
    mb = os.path.getsize(path) / 1_048_576
    print(f"  ✓  {path}  ({final.size[0]}×{final.size[1]},  {mb:.1f} MB)")
    return path
