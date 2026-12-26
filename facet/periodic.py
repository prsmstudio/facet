"""Periodic backdrops: render the next batch of the publishing queue.

Used by ``facet periodic`` and the scheduled **Periodic backdrops** workflow
(``.github/workflows/periodic.yml``). Each run picks the next ``batch_size``
sources from the queue, renders every configured preset into the media
checkout, and advances a cursor stored in ``periodic-state.json`` next to
``collections/`` on the ``media`` branch.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import load_preset
from .paths import project_root
from .pipeline import render_preset
from .sources.tmdb import normalize_id_type

PERIODIC_CONFIG_NAME = "periodic.json"
DEFAULT_STATE_NAME = "periodic-state.json"
DEFAULT_PRESETS: tuple[str, ...] = ("t1", "t1_flat", "t2", "t2_flat")
VALID_RESOLUTIONS: tuple[str, ...] = ("1080p", "4k")

#: Collections category folder -> Facet source type. ``mdblist`` is omitted
#: because its folders are list labels, not reusable source IDs.
CATEGORY_TYPES: dict[str, str] = {
    "networks": "network",
    "providers": "provider",
    "companies": "company",
    "genres": "genre",
    "keywords": "keyword",
    "collections": "collection",
    "people": "person",
    "curated": "curated",
}
VALID_SOURCE_TYPES: tuple[str, ...] = tuple(sorted(set(CATEGORY_TYPES.values())))

# curated/ folder names use hyphens; Facet's chart IDs use ``top_rated``.
_CURATED_FOLDER_IDS = {"top-rated": "top_rated"}
_ID_FOLDER_RE = re.compile(r"^(\d+)(?:-(movies|tv))?-")


@dataclass(frozen=True)
class PeriodicSource:
    """One queue entry: an entity type plus one ID (or merged IDs)."""

    type: str
    ids: tuple[str, ...]

    def __post_init__(self) -> None:
        normalized = normalize_id_type(self.type)
        if normalized not in VALID_SOURCE_TYPES:
            raise ValueError(
                f"Unknown periodic source type {self.type!r}; expected one of {', '.join(VALID_SOURCE_TYPES)}"
            )
        cleaned = tuple(str(item).strip() for item in self.ids if str(item).strip())
        if not cleaned:
            raise ValueError("Periodic source needs at least one id")
        if "*" in cleaned and len(cleaned) > 1:
            raise ValueError("Periodic wildcard '*' must be the only id")
        if normalized == "curated" and len(cleaned) > 1:
            raise ValueError("Curated periodic sources take a single chart id")
        object.__setattr__(self, "type", normalized)
        object.__setattr__(self, "ids", cleaned)

    @property
    def key(self) -> tuple[str, tuple[str, ...]]:
        return self.type, self.ids

    def label(self) -> str:
        return f"{self.type}/{' '.join(self.ids)}"

    @classmethod
    def from_dict(cls, data: Any) -> "PeriodicSource":
        if not isinstance(data, dict):
            raise ValueError("Each periodic source must be an object with 'type' and 'id'")
        unknown = sorted(set(data) - {"type", "id"})
        if unknown:
            raise ValueError(f"Unknown periodic source field(s): {', '.join(unknown)}")
        if "type" not in data or "id" not in data:
            raise ValueError("Each periodic source needs 'type' and 'id'")
        raw_id = data["id"]
        if isinstance(raw_id, (list, tuple)):
            ids = tuple(str(item) for item in raw_id)
        elif isinstance(raw_id, (str, int)) and not isinstance(raw_id, bool):
            ids = (str(raw_id),)
        else:
            raise ValueError("Periodic source 'id' must be a string, number, or list")
        return cls(str(data["type"]), ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.ids[0] if len(self.ids) == 1 else list(self.ids),
        }


@dataclass
class PeriodicPlan:
    """The parsed, validated ``periodic.json``."""

    batch_size: int = 1
    presets: list[str] = field(default_factory=lambda: list(DEFAULT_PRESETS))
    resolutions: list[str] = field(default_factory=lambda: list(VALID_RESOLUTIONS))
    sources: list[PeriodicSource] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.batch_size, int) or isinstance(self.batch_size, bool) or self.batch_size < 1:
            raise ValueError("periodic batch_size must be an integer of at least 1")
        presets = self.presets
        if isinstance(presets, (str, bytes)) or not isinstance(presets, (list, tuple)) or not presets:
            raise ValueError("periodic presets must be a non-empty list of preset names")
        cleaned_presets: list[str] = []
        for name in presets:
            if not isinstance(name, str) or not name.strip():
                raise ValueError("periodic presets must be non-empty preset names")
            cleaned_presets.append(name.strip())
        self.presets = list(dict.fromkeys(cleaned_presets))
        resolutions = self.resolutions
        if isinstance(resolutions, (str, bytes)) or not isinstance(resolutions, (list, tuple)) or not resolutions:
            raise ValueError("periodic resolutions must be a non-empty list")
        cleaned_resolutions: list[str] = []
        for res in resolutions:
            if not isinstance(res, str) or not res.strip():
                raise ValueError("periodic resolutions must be '1080p' or '4k'")
            cleaned_resolutions.append(res.strip().lower())
        bad = [res for res in cleaned_resolutions if res not in VALID_RESOLUTIONS]
        if bad:
            raise ValueError(
                f"Unknown periodic resolution(s): {', '.join(bad)}; expected {', '.join(VALID_RESOLUTIONS)}"
            )
        self.resolutions = list(dict.fromkeys(cleaned_resolutions))
        sources = self.sources
        if isinstance(sources, (str, bytes)) or not isinstance(sources, (list, tuple)):
            raise ValueError("periodic sources must be a list")
        self.sources = [
            source if isinstance(source, PeriodicSource) else PeriodicSource.from_dict(source)
            for source in sources
        ]

    @classmethod
    def from_dict(cls, data: Any) -> "PeriodicPlan":
        if not isinstance(data, dict):
            raise ValueError("periodic.json must contain a JSON object")
        unknown = sorted(
            set(data) - {"batch_size", "presets", "resolutions", "sources"}
        )
        if unknown:
            raise ValueError(f"Unknown periodic field(s): {', '.join(unknown)}")
        raw_sources = data.get("sources", [])
        if not isinstance(raw_sources, list):
            raise ValueError("periodic 'sources' must be a list")
        return cls(
            batch_size=data.get("batch_size", 1),
            presets=data.get("presets", list(DEFAULT_PRESETS)),
            resolutions=data.get("resolutions", list(VALID_RESOLUTIONS)),
            sources=[PeriodicSource.from_dict(item) for item in raw_sources],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_size": self.batch_size,
            "presets": list(self.presets),
            "resolutions": list(self.resolutions),
            "sources": [source.to_dict() for source in self.sources],
        }


def load_plan(path: str | Path | None = None) -> PeriodicPlan:
    """Load ``periodic.json`` and verify its presets exist."""
    config_path = Path(path) if path is not None else project_root() / PERIODIC_CONFIG_NAME
    if not config_path.is_file():
        raise FileNotFoundError(f"Periodic config not found: {config_path}")
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Periodic config {config_path} is not valid JSON: {exc}") from exc
    plan = PeriodicPlan.from_dict(data)
    for name in plan.presets:
        load_preset(name)
    return plan


def discover_sources(collections_dir: str | Path) -> list[PeriodicSource]:
    """List sources already present in a collections tree, sorted by folder."""
    root = Path(collections_dir)
    if not root.is_dir():
        return []
    sources: list[PeriodicSource] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    categories = sorted(
        (path for path in root.iterdir() if path.is_dir()),
        key=lambda path: path.name.lower(),
    )
    for category_dir in categories:
        source_type = CATEGORY_TYPES.get(category_dir.name)
        if source_type is None:
            continue
        items = sorted(
            (path for path in category_dir.iterdir() if path.is_dir()),
            key=lambda path: path.name.lower(),
        )
        for item_dir in items:
            if source_type == "curated":
                raw_id = _CURATED_FOLDER_IDS.get(item_dir.name.lower(), item_dir.name.lower())
            else:
                match = _ID_FOLDER_RE.match(item_dir.name)
                if not match:
                    continue
                raw_id = match.group(1) + (f"-{match.group(2)}" if match.group(2) else "")
            try:
                source = PeriodicSource(source_type, (raw_id,))
            except ValueError:
                continue
            if source.key not in seen:
                seen.add(source.key)
                sources.append(source)
    return sources


def build_queue(plan: PeriodicPlan, collections_dir: str | Path | None) -> list[PeriodicSource]:
    """Build the rotation queue from explicit sources and wildcard entries.

    An empty ``sources`` list rotates through every discovered collection.
    A source with ``"id": "*"`` expands in place to every matching source of
    that type already present in ``collections_dir`` (so new networks added
    later join the rotation automatically).
    """
    discovered: list[PeriodicSource] | None = None
    if plan.sources:
        entries = plan.sources
    else:
        discovered = discover_sources(collections_dir) if collections_dir is not None else []
        entries = discovered

    queue: list[PeriodicSource] = []
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for source in entries:
        if source.ids == ("*",):
            if discovered is None:
                discovered = discover_sources(collections_dir) if collections_dir is not None else []
            expanded = [candidate for candidate in discovered if candidate.type == source.type]
        else:
            expanded = [source]
        for candidate in expanded:
            if candidate.key in seen:
                continue
            seen.add(candidate.key)
            queue.append(candidate)
    return queue


def select_batch(
    queue: list[PeriodicSource], cursor: int, batch_size: int
) -> tuple[list[PeriodicSource], int]:
    """Return the next batch and the cursor that follows it (wraps around)."""
    if not queue:
        return [], 0
    size = max(1, int(batch_size))
    start = int(cursor) % len(queue)
    count = min(size, len(queue))
    batch = [queue[(start + offset) % len(queue)] for offset in range(count)]
    return batch, (start + count) % len(queue)


def default_state_path(collections_dir: str | Path) -> Path:
    return Path(collections_dir).parent / DEFAULT_STATE_NAME


def read_cursor(path: str | Path) -> int:
    state_path = Path(path)
    if not state_path.is_file():
        return 0
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid periodic state {state_path}: {exc}") from exc
    cursor = data.get("cursor") if isinstance(data, dict) else None
    if not isinstance(cursor, int) or isinstance(cursor, bool) or cursor < 0:
        raise ValueError(
            f"Invalid periodic state {state_path}: expected {{\"cursor\": <non-negative integer>}}"
        )
    return cursor


def write_cursor(path: str | Path, cursor: int) -> Path:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"cursor": int(cursor)}, indent=2) + "\n", encoding="utf-8"
    )
    return state_path


@dataclass
class PeriodicResult:
    queue_length: int
    cursor: int
    next_cursor: int
    batch: list[PeriodicSource]
    saved: list[Path] = field(default_factory=list)
    failures: list[tuple[PeriodicSource, str, str]] = field(default_factory=list)
    dry_run: bool = False


def run_periodic(
    plan: PeriodicPlan,
    collections_dir: str | Path,
    state_path: str | Path | None = None,
    *,
    batch_size: int | None = None,
    dry_run: bool = False,
    render: Callable[..., list[Path]] | None = None,
    log: Callable[[str], None] = print,
) -> PeriodicResult:
    """Render the next batch into ``collections_dir`` and advance the cursor.

    A failing source/preset pair is logged and skipped so one bad TMDb lookup
    does not discard the rest of the batch. The cursor only advances when at
    least one file was rendered; when everything fails the next run retries
    the same batch.
    """
    collections = Path(collections_dir)
    state = Path(state_path) if state_path is not None else default_state_path(collections)
    size = plan.batch_size if batch_size is None else int(batch_size)
    if size < 1:
        raise ValueError("batch_size must be at least 1")
    queue = build_queue(plan, collections)
    cursor = read_cursor(state)
    batch, next_cursor = select_batch(queue, cursor, size)
    result = PeriodicResult(
        queue_length=len(queue),
        cursor=cursor,
        next_cursor=next_cursor,
        batch=batch,
        dry_run=dry_run,
    )
    if dry_run or not batch:
        return result

    render_fn = render or render_preset
    if set(plan.resolutions) == set(VALID_RESOLUTIONS):
        resolution = "both"
    else:
        resolution = plan.resolutions[0]
    collections.mkdir(parents=True, exist_ok=True)
    for source in batch:
        for preset_name in plan.presets:
            try:
                preset = load_preset(preset_name)
                files = render_fn(
                    list(source.ids),
                    source.type,
                    None,
                    preset,
                    collections_dir=collections,
                    resolution=resolution,
                )
                result.saved.extend(Path(path) for path in files)
            except SystemExit as exc:
                message = str(exc).strip().lstrip("?").strip() or "render failed"
                result.failures.append((source, preset_name, message))
                log(f"  ! {source.label()} [{preset_name}]: {message}")
            except Exception as exc:  # noqa: BLE001 - keep the rest of the batch going
                message = f"{type(exc).__name__}: {exc}"
                result.failures.append((source, preset_name, message))
                log(f"  ! {source.label()} [{preset_name}]: {message}")

    if result.saved:
        write_cursor(state, next_cursor)
    return result
