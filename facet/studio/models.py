"""Request models and preset validation for the local Studio API.

These mirror the renderer's :class:`facet.config.Preset` fields so the browser
and the CLI speak exactly the same recipe format.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config import Preset

AccentChannel = Annotated[int, Field(ge=0, le=255)]
RGB = Annotated[list[AccentChannel], Field(min_length=3, max_length=3)]


class PresetModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Identity
    name: str = Field(default="studio", min_length=1, max_length=80)
    layout: Literal["t1", "t2"] = "t2"
    output_stem: str = Field(default="studio", pattern=r"^[a-z0-9][a-z0-9_-]{0,48}$")
    score_mode: Literal["recency_bonus", "sqrt_age"] = "sqrt_age"
    fetch_count: int = Field(default=60, ge=4, le=120)

    # Tile geometry
    landscape_w: int = Field(default=300, ge=80, le=800)
    portrait_w: int = Field(default=200, ge=60, le=500)
    gap: int = Field(default=8, ge=0, le=64)
    card_radius: int = Field(default=8, ge=0, le=64)
    priority_cutoff: float = Field(default=0.35, ge=0.01, le=1.0)

    # T1 stagger axis
    stagger_axis: Literal["row", "column"] = "row"

    # T2 columns
    col_pattern: list[str] = Field(default_factory=lambda: ["L", "P", "L", "P", "L", "P", "L", "P", "L"], min_length=1, max_length=24)
    col_stagger: float = Field(default=0.35, ge=0.0, le=1.0)
    random_aspect_chance: float = Field(default=0.35, ge=0.0, le=1.0)
    shuffle_seed: int = Field(default=42, ge=0, le=999_999)

    # Light falloff
    fade_left: float = Field(default=0.30, ge=0.0, le=1.0)
    fade_right: float = Field(default=1.0, ge=0.0, le=1.0)

    # Camera
    tilt_deg: float = Field(default=-10.0, ge=-45.0, le=45.0)
    offset_x: float = Field(default=0.0, ge=-1200.0, le=1200.0)
    offset_y: float = Field(default=0.0, ge=-1200.0, le=1200.0)
    pov_x: float = Field(default=1.0, ge=-1.0, le=1.0)
    pov_y: float = Field(default=-1.0, ge=-1.0, le=1.0)
    warp_strength: float = Field(default=0.37, ge=0.0, le=1.0)

    # Focal cluster
    focus_x: float = Field(default=0.75, ge=0.0, le=1.0)
    focus_y: float = Field(default=0.25, ge=0.0, le=1.0)
    focus_radius: float = Field(default=0.30, ge=0.0, le=1.5)

    # Depth of field
    dof_blur_max: float = Field(default=10.0, ge=0.0, le=40.0)
    dof_focus_x: float = Field(default=0.75, ge=0.0, le=1.0)
    dof_focus_y: float = Field(default=0.25, ge=0.0, le=1.0)
    dof_falloff: float = Field(default=1.5, ge=0.5, le=4.0)

    # Colour / output
    accent: RGB | None = None
    default_accent: RGB = Field(default_factory=lambda: [20, 60, 80])
    image_ext: Literal["jpg", "png"] = "jpg"
    jpeg_quality: int = Field(default=95, ge=60, le=100)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name cannot be blank")
        return value

    @field_validator("output_stem")
    @classmethod
    def _normalize_stem(cls, value: str) -> str:
        value = value.strip().lower()
        if not value or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in value):
            raise ValueError("use lowercase letters, numbers, hyphen or underscore")
        return value

    @field_validator("col_pattern")
    @classmethod
    def _normalize_pattern(cls, value: list[str]) -> list[str]:
        pattern = [str(part).strip().upper() for part in value]
        if any(part not in ("L", "P") for part in pattern):
            raise ValueError("column pattern entries must be 'L' or 'P'")
        return pattern

    @field_validator("image_ext", mode="before")
    @classmethod
    def _normalize_ext(cls, value: Any) -> Any:
        if isinstance(value, str):
            ext = value.strip().lower().lstrip(".")
            return "jpg" if ext == "jpeg" else ext
        return value

    def to_preset(self) -> Preset:
        return Preset.from_dict(self.model_dump())


class SourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(min_length=1, max_length=24)
    ids: list[str] = Field(default_factory=list, max_length=10)
    media: Literal["all", "movies", "tv"] = "all"
    url: str | None = Field(default=None, max_length=500)
    fetch_count: int = Field(default=60, ge=4, le=120)
    score_mode: Literal["recency_bonus", "sqrt_age"] = "sqrt_age"

    @field_validator("type")
    @classmethod
    def _normalize_type(cls, value: str) -> str:
        return value.strip().lower()


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_token: str = Field(min_length=4, max_length=64)
    client_id: str = Field(default="local", min_length=1, max_length=80)
    seq: int = Field(default=0, ge=0)
    preset: PresetModel
    show_gradient: bool = True


class RenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_token: str = Field(min_length=4, max_length=64)
    preset: PresetModel
    show_gradient: bool = True
    resolution: Literal["1080p", "4k"] = "1080p"


class RecipeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=60)
    preset: PresetModel

    @field_validator("name")
    @classmethod
    def _strip_recipe_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("name cannot be blank")
        return value
