"""Curated director collections: manifest loading and one-off batch rendering.

Directors are published in the catalog as ``collections/directors/<id>-<slug>``
but, unlike networks/studios/genres, they are deliberately **not** part of the
periodic rotation in ``periodic.json``. Run ``facet directors`` whenever the
manifest changes or you want to refresh the backdrops from each director's
popular films.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from .config import Preset, load_preset
from .paths import project_root
from .pipeline import output_dir_for, render_preset
from .sources.tmdb import _tmdb, fetch_titles

DIRECTORS_CONFIG_NAME = "directors.json"
DEFAULT_DIRECTOR_PRESETS: tuple[str, ...] = ("t1", "t1_flat", "t2", "t2_flat")
DIRECTOR_BIG_PRESETS: dict[str, str] = {
    "t1": "t1_big",
    "t1_flat": "t1_big_flat",
    "t2": "t2_big",
    "t2_flat": "t2_big_flat",
}
# Directors with only a handful of films would repeat the same small tiles
# across a standard wall; up to this many directed titles gets the sparse
# "big landscape poster" presets instead.
SPARSE_DIRECTOR_MAX_TITLES = 24


def load_directors(path: str | Path | None = None) -> list[str]:
    """Read the curated director names from ``directors.json``."""
    config_path = Path(path) if path is not None else project_root() / DIRECTORS_CONFIG_NAME
    if not config_path.is_file():
        raise FileNotFoundError(f"Directors config not found: {config_path}")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Directors config {config_path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("directors.json must contain a JSON object with a 'directors' list")
    unknown = sorted(set(data) - {"directors"})
    if unknown:
        raise ValueError(f"Unknown directors field(s): {', '.join(unknown)}")
    raw = data.get("directors")
    if not isinstance(raw, list) or not raw:
        raise ValueError("directors.json must contain a non-empty 'directors' list of names")
    names: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Each director must be a non-empty name")
        name = " ".join(item.split())
        key = name.casefold()
        if key not in seen:
            seen.add(key)
            names.append(name)
    return names


def _normalize_name(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text.casefold()).strip()


def resolve_director(name: str) -> dict[str, Any]:
    """Resolve a director name to a TMDb person row (preferring exact, Directing)."""
    data = _tmdb("/search/person", {"query": name, "page": 1}, verbose=False)
    rows = [
        row
        for row in (data.get("results") or [] if isinstance(data, dict) else [])
        if isinstance(row, dict) and row.get("id")
    ]
    wanted = _normalize_name(name)
    directing = [
        row
        for row in rows
        if str(row.get("known_for_department") or "").strip().lower() == "directing"
    ]
    for pool in (directing, rows):
        exact = [row for row in pool if _normalize_name(str(row.get("name") or "")) == wanted]
        if exact:
            return exact[0]
    if directing:
        return directing[0]
    if rows:
        return rows[0]
    raise ValueError(f"Could not resolve director {name!r} on TMDb")


@dataclass
class DirectorResult:
    """Outcome of a curated-director render run."""

    saved: list[Path] = field(default_factory=list)
    failures: list[tuple[str, str, str]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    resolved: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def all_failed(self) -> bool:
        return bool(self.failures) and not self.saved


def _resolution_names(resolution: str) -> tuple[str, ...]:
    if resolution == "both":
        return ("4k", "1080p")
    if resolution in ("1080p", "4k"):
        return (resolution,)
    raise ValueError(f"Unknown resolution: {resolution}")


def render_directors(
    names: Sequence[str],
    *,
    collections_dir: str | Path,
    presets: Sequence[str] = DEFAULT_DIRECTOR_PRESETS,
    resolution: str = "both",
    only_missing: bool = False,
    render: Callable[..., list[Path]] | None = None,
    resolve: Callable[[str], dict[str, Any]] | None = None,
    count_titles: Callable[[str], int] | None = None,
    log: Callable[[str], None] = print,
) -> DirectorResult:
    """Render curated director backdrops outside the periodic rotation.

    Each name resolves to a TMDb person and renders that person's popular
    directed films (see the ``director`` source type) into
    ``collections/directors/<person-id>-<slug>/backdrops``.

    Sparse filmographies (at most ``SPARSE_DIRECTOR_MAX_TITLES`` directed
    titles) automatically use the ``*_big`` presets, which keep the same output
    stems but render larger landscape posters with less repetition. Explicit
    custom preset names outside the default set are always honored as given.
    """
    render_fn = render or render_preset
    resolve_fn = resolve or resolve_director
    base_presets = [(name, load_preset(name)) for name in presets]
    big_presets: dict[str, Preset] = {}
    for base_name, _ in base_presets:
        big_name = DIRECTOR_BIG_PRESETS.get(base_name)
        if not big_name:
            continue
        try:
            big_presets[base_name] = load_preset(big_name)
        except FileNotFoundError:
            pass
    resolutions = _resolution_names(resolution)
    result = DirectorResult()

    def count_fn(person_id: str) -> int:
        if count_titles is not None:
            return count_titles(person_id)
        fetch_count = max([60, *(preset.fetch_count for _, preset in base_presets)])
        return len(fetch_titles(person_id, "director", fetch_count, verbose=False))

    for name in names:
        try:
            person = resolve_fn(name)
        except Exception as exc:  # noqa: BLE001 - report and keep going
            message = str(exc).strip()
            result.failures.append((name, "", message))
            log(f"  ! {name}: {message}")
            continue
        person_id = str(person["id"])
        result.resolved[name] = person
        sparse = False
        try:
            title_count = count_fn(person_id)
        except Exception as exc:  # noqa: BLE001 - fall back to the standard look
            log(f"  ! {name}: could not count directed titles ({exc}); using standard look")
        else:
            sparse = 0 < title_count <= SPARSE_DIRECTOR_MAX_TITLES
            if sparse:
                log(f"  {name}: {title_count} directed title(s) - using big landscape look")
        out_dir = output_dir_for([person_id], "director", collections_dir)
        seen_stems: set[str] = set()
        for base_name, base_preset in base_presets:
            preset = big_presets.get(base_name, base_preset) if sparse else base_preset
            if preset.output_stem in seen_stems:
                continue
            seen_stems.add(preset.output_stem)
            if only_missing:
                ext = (preset.image_ext or "jpg").lower().lstrip(".")
                if ext == "jpeg":
                    ext = "jpg"
                expected = [
                    out_dir / f"{preset.output_stem}_{res}.{ext}" for res in resolutions
                ]
                if all(path.exists() for path in expected):
                    result.skipped.append(f"{name}/{preset.name}")
                    continue
            try:
                files = render_fn(
                    [person_id],
                    "director",
                    None,
                    preset,
                    collections_dir=collections_dir,
                    resolution=resolution,
                )
            except SystemExit as exc:
                message = str(exc).strip().lstrip("?").lstrip("✗").strip() or "render failed"
                result.failures.append((name, preset.name, message))
                log(f"  ! {name} [{preset.name}]: {message}")
                continue
            except Exception as exc:  # noqa: BLE001 - keep the rest of the batch going
                message = f"{type(exc).__name__}: {exc}"
                result.failures.append((name, preset.name, message))
                log(f"  ! {name} [{preset.name}]: {message}")
                continue
            result.saved.extend(Path(path) for path in files)
            log(f"  ✓ {name} [{preset.name}] -> {out_dir}")

    return result
