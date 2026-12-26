"""Logo card rendering - brand logos composed onto cinematic card backgrounds.

Ported from the legacy ``prism-wallpapers/scripts/logo_cards.py`` generator and
extended with square / portrait canvases, free logo placement and live Studio
editing. Every look can still be serialised to the original background grammar
(``linear:151515:282828:45``, ``radial:...``, ``dual:...``) so card recipes stay
compatible with the old publishing pipeline.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

# Logical 1080p canvases. 4K doubles every dimension.
CARD_ASPECTS: dict[str, dict[str, Any]] = {
    "landscape": {"label": "Landscape", "ratio": "16:9", "width": 1920, "height": 1080},
    "square": {"label": "Square", "ratio": "1:1", "width": 1080, "height": 1080},
    "portrait": {"label": "Portrait", "ratio": "9:16", "width": 1080, "height": 1920},
}
ASPECT_ORDER = ["landscape", "square", "portrait"]

RESOLUTION_SCALE: dict[str, float] = {"1080p": 1.0, "4k": 2.0}
BG_TYPES = ["transparent", "solid", "linear", "radial", "dual"]

LEGACY_MARGIN = 240
LEGACY_EDGE_GUARD = 80

# Original logo_cards.py DESIGN_HOTFIXES. The script matched these against the
# logo filename even though the keys carry the ``card_`` output prefix; we match
# the produced card filename (card_<logo stem>.png) so the listed cards get the
# hand-tuned placement they were meant to have.
LEGACY_HOTFIXES: dict[str, dict[str, float]] = {
    "card_6_": {"nudge_x": -15, "nudge_y": -12, "scale_mod": 1.0},
    "card_6219_": {"nudge_x": -35, "nudge_y": 0, "scale_mod": 1.0},
    "card_2552_": {"nudge_x": 0, "nudge_y": 0, "scale_mod": 1.15},
    "card_2739_": {"nudge_x": 0, "nudge_y": 0, "scale_mod": 1.15},
    "card_1112_": {"nudge_x": 0, "nudge_y": 0, "scale_mod": 1.15},
}

HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
IMAGE_FORMATS = ("png", "jpg")


def normalize_hex(value: str) -> str:
    match = HEX_RE.fullmatch(str(value).strip())
    if not match:
        raise ValueError(f"'{value}' is not a 6-digit hex colour")
    return "#" + match.group(1).lower()


def _hex_rgb(value: str) -> tuple[int, int, int]:
    hex_value = normalize_hex(value)[1:]
    return int(hex_value[0:2], 16), int(hex_value[2:4], 16), int(hex_value[4:6], 16)


def _fmt_number(value: float, max_decimals: int = 4) -> str:
    text = f"{float(value):.{max_decimals}f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


@dataclass
class CardLook:
    """Every editable parameter of a logo card."""

    aspect: str = "landscape"
    bg_type: str = "linear"

    solid_color: str = "#151515"

    linear_from: str = "#151515"
    linear_to: str = "#282828"
    linear_angle: float = 45.0

    radial_core: str = "#24242c"
    radial_outer: str = "#0f0f13"
    radial_cx: float = 0.35
    radial_cy: float = 0.35

    dual_core1: str = "#2d1d2d"
    dual_core2: str = "#231a3a"
    dual_outer: str = "#0e0914"
    dual_cx1: float = 0.3
    dual_cy1: float = 0.5
    dual_cx2: float = 0.7
    dual_cy2: float = 0.5

    margin: int = LEGACY_MARGIN
    scale: float = 1.0
    offset_x: float = 0.0
    offset_y: float = 0.0
    crop: bool = True
    opacity: float = 1.0

    format: str = "png"
    jpeg_quality: int = 95
    stem: str = "logo_card"

    def __post_init__(self) -> None:
        if self.aspect not in CARD_ASPECTS:
            raise ValueError(f"Unknown card aspect: {self.aspect!r}")
        if self.bg_type not in BG_TYPES:
            raise ValueError(f"Unknown card background type: {self.bg_type!r}")
        self.format = str(self.format).lower().lstrip(".")
        if self.format == "jpeg":
            self.format = "jpg"
        if self.format not in IMAGE_FORMATS:
            raise ValueError("Card format must be 'png' or 'jpg'")
        for name in (
            "solid_color",
            "linear_from",
            "linear_to",
            "radial_core",
            "radial_outer",
            "dual_core1",
            "dual_core2",
            "dual_outer",
        ):
            setattr(self, name, normalize_hex(getattr(self, name)))
        if self.bg_type == "transparent" and self.format == "jpg":
            raise ValueError("Transparent cards must be saved as PNG")

    @classmethod
    def from_dict(cls, data: dict[str, Any] | "CardLook") -> "CardLook":
        if isinstance(data, CardLook):
            return cls(**data.to_dict())
        known = {f.name for f in fields(cls)}
        clean = {key: value for key, value in dict(data).items() if key in known}
        # Ignore informational fields that recipes may carry alongside the look.
        return cls(**clean)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @property
    def logical_size(self) -> tuple[int, int]:
        spec = CARD_ASPECTS[self.aspect]
        return int(spec["width"]), int(spec["height"])

    @property
    def bg_spec(self) -> str:
        """Legacy ``logo_cards.py`` background string for this look."""
        if self.bg_type == "transparent":
            return "transparent"
        if self.bg_type == "solid":
            return self.solid_color.lstrip("#")
        if self.bg_type == "linear":
            return (
                f"linear:{self.linear_from.lstrip('#')}:{self.linear_to.lstrip('#')}:"
                f"{_fmt_number(self.linear_angle)}"
            )
        if self.bg_type == "radial":
            return (
                f"radial:{self.radial_core.lstrip('#')}:{self.radial_outer.lstrip('#')}:"
                f"{_fmt_number(self.radial_cx)}:{_fmt_number(self.radial_cy)}"
            )
        return (
            f"dual:{self.dual_core1.lstrip('#')}:{self.dual_core2.lstrip('#')}:"
            f"{self.dual_outer.lstrip('#')}:{_fmt_number(self.dual_cx1)}:{_fmt_number(self.dual_cy1)}:"
            f"{_fmt_number(self.dual_cx2)}:{_fmt_number(self.dual_cy2)}"
        )

    @property
    def legacy_bg_name(self) -> str:
        """Folder-friendly background name used by the old ``cards/`` tree."""
        return self.bg_spec.replace(":", "_").replace("#", "")

    def recipe(self, name: str | None = None) -> dict[str, Any]:
        """JSON-ready recipe (look fields plus the legacy background string)."""
        data = self.to_dict()
        if name:
            data = {"name": name, **data}
        data["bg_spec"] = self.bg_spec
        return data


def parse_bg_spec(spec: str | None) -> dict[str, Any]:
    """Parse a legacy background spec into CardLook field overrides."""
    if spec is None or not str(spec).strip() or str(spec).strip().lower() == "transparent":
        return {"bg_type": "transparent"}
    parts = str(spec).strip().split(":")
    kind = parts[0].lower()

    if len(parts) == 1:
        return {"bg_type": "solid", "solid_color": normalize_hex(parts[0])}

    if kind == "linear" and len(parts) >= 3:
        angle = float(parts[3]) if len(parts) >= 4 and parts[3] != "" else 0.0
        return {
            "bg_type": "linear",
            "linear_from": normalize_hex(parts[1]),
            "linear_to": normalize_hex(parts[2]),
            "linear_angle": angle,
        }

    if kind == "radial" and len(parts) >= 3:
        cx = float(parts[3]) if len(parts) >= 5 else 0.5
        cy = float(parts[4]) if len(parts) >= 5 else 0.5
        return {
            "bg_type": "radial",
            "radial_core": normalize_hex(parts[1]),
            "radial_outer": normalize_hex(parts[2]),
            "radial_cx": cx,
            "radial_cy": cy,
        }

    if kind == "dual" and len(parts) >= 8:
        values = [float(parts[idx]) for idx in range(4, 8)]
        return {
            "bg_type": "dual",
            "dual_core1": normalize_hex(parts[1]),
            "dual_core2": normalize_hex(parts[2]),
            "dual_outer": normalize_hex(parts[3]),
            "dual_cx1": values[0],
            "dual_cy1": values[1],
            "dual_cx2": values[2],
            "dual_cy2": values[3],
        }

    if len(parts) == 2:
        # Old fallback: vertical two-colour gradient (top -> bottom).
        return {
            "bg_type": "linear",
            "linear_from": normalize_hex(parts[0]),
            "linear_to": normalize_hex(parts[1]),
            "linear_angle": 90.0,
        }

    raise ValueError(f"Unrecognised background spec: {spec!r}")


def look_from_bg_spec(spec: str | None, **extra: Any) -> CardLook:
    data = parse_bg_spec(spec)
    data.update(extra)
    return CardLook.from_dict(data)


def legacy_hotfix_for(logo_stem: str) -> dict[str, float] | None:
    """Return the legacy hand-tuned placement for a logo stem, if any."""
    filename = f"card_{logo_stem}.png"
    for key, config in LEGACY_HOTFIXES.items():
        if key in filename:
            return config
    return None


# ---------------------------------------------------------------------------
# Background generation (vectorised port of the legacy pixel loops)
# ---------------------------------------------------------------------------


def _background_array(look: CardLook, width: int, height: int) -> np.ndarray:
    """Return an RGBA float32-free uint8 array for the card background."""
    out = np.empty((height, width, 4), dtype=np.uint8)
    xs = np.arange(width, dtype=np.float64)
    ys = np.arange(height, dtype=np.float64)

    if look.bg_type == "transparent":
        out[:] = 0
        return out

    if look.bg_type == "solid":
        out[..., 0:3] = _hex_rgb(look.solid_color)
        out[..., 3] = 255
        return out

    X, Y = np.meshgrid(xs, ys)

    if look.bg_type == "linear":
        rad = math.radians(float(look.linear_angle))
        dx, dy = math.cos(rad), math.sin(rad)
        half_w, half_h = width / 2.0, height / 2.0
        corners = [
            (-half_w, -half_h),
            (half_w, -half_h),
            (-half_w, half_h),
            (half_w, half_h),
        ]
        projections = [cx * dx + cy * dy for cx, cy in corners]
        min_p, max_p = min(projections), max(projections)
        dist = max_p - min_p
        proj = (X - half_w) * dx + (Y - half_h) * dy
        if dist != 0:
            t = np.clip((proj - min_p) / dist, 0.0, 1.0)
        else:
            t = np.zeros_like(proj)
        c1 = np.array(_hex_rgb(look.linear_from), dtype=np.float64)
        c2 = np.array(_hex_rgb(look.linear_to), dtype=np.float64)
        rgb = c1[None, None, :] * (1.0 - t[..., None]) + c2[None, None, :] * t[..., None]
        out[..., 0:3] = rgb.astype(np.uint8)
        out[..., 3] = 255
        return out

    if look.bg_type == "radial":
        px = float(look.radial_cx) * width
        py = float(look.radial_cy) * height
        # Kept identical to logo_cards.py, including its max-distance formula.
        max_d = math.sqrt(max(px, width - px) ** 2 + math.sqrt(max(py, height - py) ** 2))
        dist = np.sqrt((X - px) ** 2 + (Y - py) ** 2)
        t = np.minimum(1.0, dist / max_d) if max_d > 0 else np.zeros_like(dist)
        c1 = np.array(_hex_rgb(look.radial_core), dtype=np.float64)
        c2 = np.array(_hex_rgb(look.radial_outer), dtype=np.float64)
        rgb = c1[None, None, :] * (1.0 - t[..., None]) + c2[None, None, :] * t[..., None]
        out[..., 0:3] = rgb.astype(np.uint8)
        out[..., 3] = 255
        return out

    if look.bg_type == "dual":
        rgb1 = np.array(_hex_rgb(look.dual_core1), dtype=np.float64)
        rgb2 = np.array(_hex_rgb(look.dual_core2), dtype=np.float64)
        rgb_out = np.array(_hex_rgb(look.dual_outer), dtype=np.float64)
        px1, py1 = float(look.dual_cx1) * width, float(look.dual_cy1) * height
        px2, py2 = float(look.dual_cx2) * width, float(look.dual_cy2) * height
        max_d = math.sqrt(width**2 + height**2) * 0.45
        d1 = np.sqrt((X - px1) ** 2 + (Y - py1) ** 2)
        d2 = np.sqrt((X - px2) ** 2 + (Y - py2) ** 2)
        op1 = np.maximum(0.0, 1.0 - d1 / max_d)
        op2 = np.maximum(0.0, 1.0 - d2 / max_d)
        total = op1 + op2
        overlap = total > 1.0
        if np.any(overlap):
            safe = np.where(overlap, total, 1.0)
            op1 = np.where(overlap, op1 / safe, op1)
            op2 = np.where(overlap, op2 / safe, op2)
        op_out = np.maximum(0.0, 1.0 - (op1 + op2))
        rgb = (
            rgb1[None, None, :] * op1[..., None]
            + rgb2[None, None, :] * op2[..., None]
            + rgb_out[None, None, :] * op_out[..., None]
        )
        out[..., 0:3] = rgb.astype(np.uint8)
        out[..., 3] = 255
        return out

    raise ValueError(f"Unknown card background type: {look.bg_type!r}")


# ---------------------------------------------------------------------------
# Logo composition
# ---------------------------------------------------------------------------


def prepare_logo(logo: Image.Image, look: CardLook) -> Image.Image:
    img = logo.convert("RGBA")
    if look.crop:
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
    if img.width < 1 or img.height < 1:
        raise ValueError("The logo image is empty")
    return img


def _placement(
    logo_w: int, logo_h: int, look: CardLook, width: int, height: int, factor: float
) -> tuple[int, int, int, int]:
    """Return (nw, nh, ox, oy) in output pixels."""
    margin = float(look.margin) * factor
    avail_w = max(1.0, width - 2.0 * margin)
    avail_h = max(1.0, height - 2.0 * margin)
    fit = min(avail_w / logo_w, avail_h / logo_h)
    total = fit * float(look.scale)
    nw = max(1, int(logo_w * total))
    nh = max(1, int(logo_h * total))
    guard = max(1, int(LEGACY_EDGE_GUARD * factor))
    nw = min(nw, max(1, width - guard))
    nh = min(nh, max(1, height - guard))
    ox = (width - nw) // 2 + int(round(float(look.offset_x) * factor))
    oy = (height - nh) // 2 + int(round(float(look.offset_y) * factor))
    return nw, nh, ox, oy


def _render_size(look: CardLook, resolution: str | float) -> tuple[int, int, float]:
    base_w, base_h = look.logical_size
    if isinstance(resolution, str):
        if resolution not in RESOLUTION_SCALE:
            raise ValueError(f"Unknown card resolution: {resolution!r}")
        factor = RESOLUTION_SCALE[resolution]
    else:
        factor = float(resolution)
    return max(1, int(round(base_w * factor))), max(1, int(round(base_h * factor))), factor


def render_card(logo: Image.Image, look: CardLook | dict[str, Any], resolution: str | float = "1080p") -> Image.Image:
    """Render a logo card and return an RGBA Pillow image."""
    look = look if isinstance(look, CardLook) else CardLook.from_dict(look)
    width, height, factor = _render_size(look, resolution)
    arr = _background_array(look, width, height)
    canvas = Image.fromarray(arr, "RGBA")
    prepared = prepare_logo(logo, look)
    lw, lh = prepared.size
    nw, nh, ox, oy = _placement(lw, lh, look, width, height, factor)
    resized = prepared.resize((nw, nh), Image.Resampling.LANCZOS)
    if abs(float(look.opacity) - 1.0) > 1e-9:
        opacity = max(0.0, min(1.0, float(look.opacity)))
        alpha = resized.getchannel("A").point([int(round(a * opacity)) for a in range(256)])
        resized.putalpha(alpha)

    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(width, ox + nw), min(height, oy + nh)
    if x1 > x0 and y1 > y0:
        piece = resized.crop((x0 - ox, y0 - oy, x1 - ox, y1 - oy))
        canvas.alpha_composite(piece, dest=(x0, y0))
    return canvas


def card_logo_bounds(logo: Image.Image, look: CardLook | dict[str, Any], resolution: str | float = "1080p") -> dict[str, Any]:
    """Where the logo lands on the canvas, in output pixels and 0..1 fractions."""
    look = look if isinstance(look, CardLook) else CardLook.from_dict(look)
    width, height, factor = _render_size(look, resolution)
    prepared = prepare_logo(logo, look)
    lw, lh = prepared.size
    nw, nh, ox, oy = _placement(lw, lh, look, width, height, factor)
    return {
        "x": ox / width,
        "y": oy / height,
        "w": nw / width,
        "h": nh / height,
        "cx": (ox + nw / 2.0) / width,
        "cy": (oy + nh / 2.0) / height,
        "px": {"x": ox, "y": oy, "w": nw, "h": nh},
        "canvas": {"width": width, "height": height},
    }


def preview_resolution(look: CardLook, long_side: int = 960) -> float:
    """Render scale for the live Studio preview (fits inside ``long_side``)."""
    base_w, base_h = look.logical_size
    return float(long_side) / float(max(base_w, base_h))


def save_card(
    image: Image.Image,
    path: str | Path,
    fmt: str,
    jpeg_quality: int = 95,
) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = "jpg" if fmt in ("jpg", "jpeg") else "png"
    if ext == "jpg":
        if image.mode == "RGBA" and image.getchannel("A").getextrema()[0] < 255:
            raise ValueError("Transparent cards must be saved as PNG")
        image.convert("RGB").save(path, "JPEG", quality=int(jpeg_quality), optimize=True)
    else:
        image.save(path, "PNG", optimize=False)
    return path


# ---------------------------------------------------------------------------
# Built-in starting looks (mirroring the shipped prism-wallpapers cards)
# ---------------------------------------------------------------------------

CARD_PRESETS: list[dict[str, Any]] = [
    {
        "id": "twilight",
        "label": "Twilight",
        "note": "Linear graphite gradient · 45°",
        "look": CardLook(bg_type="linear", linear_from="#151515", linear_to="#282828", linear_angle=45.0).to_dict(),
    },
    {
        "id": "charcoal",
        "label": "Charcoal",
        "note": "Radial spotlight · off-centre",
        "look": CardLook(
            bg_type="radial",
            radial_core="#24242c",
            radial_outer="#0f0f13",
            radial_cx=0.35,
            radial_cy=0.35,
        ).to_dict(),
    },
    {
        "id": "smoke",
        "label": "Smoke mesh",
        "note": "Two-point dual mesh",
        "look": CardLook(
            bg_type="dual",
            dual_core1="#2d1d2d",
            dual_core2="#231a3a",
            dual_outer="#0e0914",
            dual_cx1=0.3,
            dual_cy1=0.5,
            dual_cx2=0.7,
            dual_cy2=0.5,
        ).to_dict(),
    },
    {
        "id": "black",
        "label": "Solid black",
        "note": "Flat #000000 stage",
        "look": CardLook(bg_type="solid", solid_color="#000000").to_dict(),
    },
    {
        "id": "paper",
        "label": "Warm paper",
        "note": "Flat ivory stage for dark logos",
        "look": CardLook(bg_type="solid", solid_color="#f3efe6").to_dict(),
    },
    {
        "id": "transparent",
        "label": "Transparent",
        "note": "Logo only · PNG export",
        "look": CardLook(bg_type="transparent", format="png").to_dict(),
    },
]

DEFAULT_CARD_LOOK: dict[str, Any] = CardLook().to_dict()
