"""Preset configuration for Facet renders.

Every tunable lives in a :class:`Preset` so the CLI, the batch pipeline and the
future Studio UI all speak the same language: JSON preset files.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional

from .paths import presets_dir

# Output resolutions: name -> (width, height, layout scale)
RESOLUTIONS: dict[str, tuple[int, int, float]] = {
    "4k": (3840, 2160, 2.0),
    "1080p": (1920, 1080, 1.0),
}


@dataclass
class Preset:
    # Identity
    name: str = "t1"
    layout: str = "t1"  # "t1" (landscape grid) or "t2" (mixed portrait/landscape)
    output_stem: str = "t1"  # filenames: <stem>_<resolution>.<ext>
    score_mode: str = "recency_bonus"  # "recency_bonus" (T1) or "sqrt_age" (T2)
    fetch_count: int = 60

    # Tile geometry (pixels at 1080p, scaled x2 for 4K)
    landscape_w: int = 400
    portrait_w: int = 200
    gap: int = 8
    card_radius: int = 8
    priority_cutoff: float = 0.35  # first fraction of images reserved for focal tiles

    # T1 layout
    stagger_axis: str = "row"  # "row" or "column"

    # T2 layout
    col_pattern: list[str] = field(default_factory=lambda: ["L", "P", "L", "P", "L", "P", "L", "P", "L"])
    col_stagger: float = 0.35
    random_aspect_chance: float = 0.35
    shuffle_seed: int = 42

    # Fade left (dim) -> right (bright)
    fade_left: float = 0.30
    fade_right: float = 1.00

    # Camera
    tilt_deg: float = -10.0  # used when pov_x == pov_y == 0
    offset_x: float = 0.0  # pan in pixels at 1080p, used when pov_x == pov_y == 0
    offset_y: float = 0.0
    pov_x: float = 0.0  # -1..1; 0,0 switches to flat/tilt mode
    pov_y: float = 0.0
    warp_strength: float = 1.0  # 0..1; 1 = full keystone (18.5% corner inset at |pov|=1)

    # Focal cluster — best titles cluster around this normalized point
    focus_x: float = 0.7
    focus_y: float = 0.2
    focus_radius: float = 0.35

    # Depth-of-field blur
    dof_blur_max: float = 10.0
    dof_focus_x: float = 0.75
    dof_focus_y: float = 0.25
    dof_falloff: float = 1.5

    # Colour / output
    accent: Optional[list[int]] = None  # RGB glow colour; None -> default_accent
    default_accent: list[int] = field(default_factory=lambda: [20, 60, 80])
    image_ext: str = "jpg"  # "jpg" or "png"
    jpeg_quality: int = 95

    # ------------------------------------------------------------------
    def __post_init__(self) -> None:
        self.layout = str(self.layout).lower()
        if self.layout not in ("t1", "t2"):
            raise ValueError(f"Unknown layout {self.layout!r} (expected 't1' or 't2')")
        self.col_pattern = [str(c).upper() for c in self.col_pattern]
        self.image_ext = str(self.image_ext).lower().lstrip(".")

    def resolved_accent(self, override: Optional[list[int] | tuple[int, int, int]] = None) -> tuple[int, int, int]:
        value = override if override is not None else (self.accent if self.accent is not None else self.default_accent)
        r, g, b = value
        return (int(r), int(g), int(b))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Preset":
        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"Unknown preset field(s): {', '.join(unknown)}")
        return cls(**data)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path


def list_presets() -> list[str]:
    directory = presets_dir()
    if not directory.is_dir():
        return []
    return sorted(p.stem for p in directory.glob("*.json"))


def load_preset(name_or_path: str | Path) -> Preset:
    """Load a preset by name (from ``presets/``) or by explicit JSON path."""
    candidate = Path(name_or_path)
    if not candidate.exists():
        name = str(name_or_path)
        if not name.endswith(".json"):
            name = f"{name}.json"
        candidate = presets_dir() / name
    if not candidate.exists():
        available = ", ".join(list_presets()) or "(none found)"
        raise FileNotFoundError(
            f"Preset {name_or_path!r} not found. Available presets: {available}"
        )
    try:
        data = json.loads(candidate.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Preset {candidate} is not valid JSON: {exc}") from exc
    return Preset.from_dict(data)
