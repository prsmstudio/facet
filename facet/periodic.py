"""Periodic backdrops: render the next batch of the publishing queues.

Used by ``facet periodic`` and the scheduled **Periodic backdrops** workflow
(``.github/workflows/periodic.yml``). ``periodic.json`` describes independent
rotation *lanes* (for example a ``fast`` lane for curated charts and networks
and a ``monthly`` lane for companies, genres and providers). Each run picks
the next ``batch_size`` sources of every selected lane, renders each into the
media checkout, and advances that lane's cursor stored in
``periodic-state.json`` next to ``collections/`` on the ``media`` branch.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .config import load_preset
from .paths import project_root
from .pipeline import render_preset
from .sources.tmdb import normalize_id_type

PERIODIC_CONFIG_NAME = "periodic.json"
DEFAULT_STATE_NAME = "periodic-state.json"
DEFAULT_PRESETS: tuple[str, ...] = ("t1", "t1_flat", "t2", "t2_flat")
VALID_RESOLUTIONS: tuple[str, ...] = ("1080p", "4k")

#: Collections category folder -> Facet source type. ``mdblist`` and
#: ``letterboxd`` are omitted because their folders are list labels, not reusable
#: source IDs; ``directors`` is omitted because curated directors are rendered
#: on demand with ``facet directors`` outside the periodic rotation.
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "id": self.ids[0] if len(self.ids) == 1 else list(self.ids),
        }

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


@dataclass
class PeriodicLane:
    """One independent rotation queue with its own cursor and step size."""

    name: str
    batch_size: int = 1
    every_days: int | None = None
    sources: list[PeriodicSource] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError("periodic lane name must be a non-empty string")
        self.name = self.name.strip()
        if (
            not isinstance(self.batch_size, int)
            or isinstance(self.batch_size, bool)
            or self.batch_size < 1
        ):
            raise ValueError(
                f"periodic lane '{self.name}' batch_size must be an integer of at least 1"
            )
        if self.every_days is not None and (
            not isinstance(self.every_days, int)
            or isinstance(self.every_days, bool)
            or self.every_days < 1
        ):
            raise ValueError(
                f"periodic lane '{self.name}' every_days must be a positive integer"
            )
        sources = self.sources
        if isinstance(sources, (str, bytes)) or not isinstance(sources, (list, tuple)):
            raise ValueError(f"periodic lane '{self.name}' sources must be a list")
        self.sources = [
            source if isinstance(source, PeriodicSource) else PeriodicSource.from_dict(source)
            for source in sources
        ]

    @classmethod
    def from_dict(cls, name: Any, data: Any) -> "PeriodicLane":
        if not isinstance(name, str) or not name.strip():
            raise ValueError("periodic lane name must be a non-empty string")
        lane_name = name.strip()
        if not isinstance(data, dict):
            raise ValueError(f"periodic lane '{lane_name}' must be a JSON object")
        unknown = sorted(set(data) - {"batch_size", "every_days", "sources"})
        if unknown:
            raise ValueError(
                f"Unknown periodic lane field(s) for '{lane_name}': {', '.join(unknown)}"
            )
        raw_sources = data.get("sources", [])
        if not isinstance(raw_sources, list):
            raise ValueError(f"periodic lane '{lane_name}' sources must be a list")
        return cls(
            name=lane_name,
            batch_size=data.get("batch_size", 1),
            every_days=data.get("every_days"),
            sources=[PeriodicSource.from_dict(item) for item in raw_sources],
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.every_days is not None:
            out["every_days"] = self.every_days
        out["batch_size"] = self.batch_size
        out["sources"] = [source.to_dict() for source in self.sources]
        return out


@dataclass
class PeriodicPlan:
    """The parsed, validated ``periodic.json``."""

    presets: list[str] = field(default_factory=lambda: list(DEFAULT_PRESETS))
    resolutions: list[str] = field(default_factory=lambda: list(VALID_RESOLUTIONS))
    lanes: list[PeriodicLane] = field(default_factory=lambda: [PeriodicLane("default")])

    def __post_init__(self) -> None:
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
        if (
            isinstance(resolutions, (str, bytes))
            or not isinstance(resolutions, (list, tuple))
            or not resolutions
        ):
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

        raw_lanes = self.lanes
        if isinstance(raw_lanes, Mapping):
            parsed_lanes = [
                value if isinstance(value, PeriodicLane) else PeriodicLane.from_dict(name, value)
                for name, value in raw_lanes.items()
            ]
        elif isinstance(raw_lanes, (list, tuple)):
            parsed_lanes = []
            for lane in raw_lanes:
                if isinstance(lane, PeriodicLane):
                    parsed_lanes.append(lane)
                elif isinstance(lane, dict):
                    if "name" not in lane:
                        raise ValueError("Each periodic lane needs a 'name'")
                    payload = {key: value for key, value in lane.items() if key != "name"}
                    parsed_lanes.append(PeriodicLane.from_dict(lane["name"], payload))
                else:
                    raise ValueError("periodic lanes must be PeriodicLane objects or lane objects")
        else:
            raise ValueError("periodic lanes must be a list or mapping of lanes")
        if not parsed_lanes:
            raise ValueError("periodic lanes must contain at least one lane")
        names = [lane.name for lane in parsed_lanes]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError(f"Duplicate periodic lane name(s): {', '.join(duplicates)}")
        self.lanes = parsed_lanes

    @property
    def lane_names(self) -> list[str]:
        return [lane.name for lane in self.lanes]

    def lane(self, name: str) -> PeriodicLane:
        for lane in self.lanes:
            if lane.name == name:
                return lane
        raise ValueError(
            f"Unknown periodic lane {name!r}; expected one of {', '.join(self.lane_names)}"
        )

    @classmethod
    def from_dict(cls, data: Any) -> "PeriodicPlan":
        if not isinstance(data, dict):
            raise ValueError("periodic.json must contain a JSON object")
        unknown = sorted(set(data) - {"lanes", "batch_size", "presets", "resolutions", "sources"})
        if unknown:
            raise ValueError(f"Unknown periodic field(s): {', '.join(unknown)}")
        presets = data.get("presets", list(DEFAULT_PRESETS))
        resolutions = data.get("resolutions", list(VALID_RESOLUTIONS))
        if "lanes" in data:
            if "batch_size" in data or "sources" in data:
                raise ValueError(
                    "periodic 'lanes' cannot be combined with top-level 'batch_size' or 'sources'"
                )
            raw_lanes = data["lanes"]
            if not isinstance(raw_lanes, dict) or not raw_lanes:
                raise ValueError("periodic lanes must be a non-empty JSON object")
            lanes = [PeriodicLane.from_dict(name, raw) for name, raw in raw_lanes.items()]
        else:
            raw_sources = data.get("sources", [])
            if not isinstance(raw_sources, list):
                raise ValueError("periodic 'sources' must be a list")
            lanes = [
                PeriodicLane(
                    name="default",
                    batch_size=data.get("batch_size", 1),
                    sources=[PeriodicSource.from_dict(item) for item in raw_sources],
                )
            ]
        return cls(presets=presets, resolutions=resolutions, lanes=lanes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "presets": list(self.presets),
            "resolutions": list(self.resolutions),
            "lanes": {lane.name: lane.to_dict() for lane in self.lanes},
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


def build_queue(
    lane: PeriodicLane | PeriodicPlan, collections_dir: str | Path | None
) -> list[PeriodicSource]:
    """Build a rotation queue from explicit sources and wildcard entries.

    An empty ``sources`` list rotates through every discovered collection.
    A source with ``"id": "*"`` expands in place to every matching source of
    that type already present in ``collections_dir`` (so new networks added
    later join the rotation automatically). For convenience a single-lane
    ``PeriodicPlan`` may be passed instead of a ``PeriodicLane``.
    """
    if isinstance(lane, PeriodicPlan):
        if len(lane.lanes) != 1:
            raise ValueError("Pass a PeriodicLane to build_queue when the plan has several lanes")
        lane = lane.lanes[0]
    discovered: list[PeriodicSource] | None = None
    if lane.sources:
        entries = lane.sources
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


def coverage_days(queue_length: int, batch_size: int) -> int:
    """Runs needed to visit every source in a queue once (ceil division)."""
    if queue_length <= 0:
        return 0
    return math.ceil(queue_length / max(1, int(batch_size)))


def default_state_path(collections_dir: str | Path) -> Path:
    return Path(collections_dir).parent / DEFAULT_STATE_NAME


def _state_cursor(value: Any, state_path: Path, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(
            f"Invalid periodic state {state_path}: {where} must be a non-negative integer cursor"
        )
    return value


def read_state(path: str | Path, lane_names: Sequence[str] | None = None) -> dict[str, int]:
    """Read per-lane cursors from ``periodic-state.json``.

    The multi-lane shape is ``{"lanes": {"fast": {"cursor": 5}, ...}}``.
    The legacy single-lane shape ``{"cursor": 5}`` is mapped to the first name
    in ``lane_names`` (or ``"default"`` when none are given).
    """
    state_path = Path(path)
    if not state_path.is_file():
        return {}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid periodic state {state_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(
            f"Invalid periodic state {state_path}: expected a JSON object with 'lanes' or 'cursor'"
        )
    if "lanes" in data:
        unknown = sorted(set(data) - {"lanes"})
        if unknown:
            raise ValueError(
                f"Invalid periodic state {state_path}: unknown field(s) {', '.join(unknown)}"
            )
        lanes = data["lanes"]
        if not isinstance(lanes, dict):
            raise ValueError(f"Invalid periodic state {state_path}: 'lanes' must be a JSON object")
        cursors: dict[str, int] = {}
        for name, entry in lanes.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"Invalid periodic state {state_path}: lane names must be non-empty")
            if not isinstance(entry, dict) or set(entry) != {"cursor"}:
                raise ValueError(
                    f"Invalid periodic state {state_path}: lane '{name}' must be {{\"cursor\": <non-negative integer>}}"
                )
            cursors[name] = _state_cursor(entry["cursor"], state_path, f"lane '{name}'")
        return cursors
    if "cursor" in data:
        unknown = sorted(set(data) - {"cursor"})
        if unknown:
            raise ValueError(
                f"Invalid periodic state {state_path}: unknown field(s) {', '.join(unknown)}"
            )
        cursor = _state_cursor(data["cursor"], state_path, "'cursor'")
        target = lane_names[0] if lane_names else "default"
        return {target: cursor}
    raise ValueError(
        f"Invalid periodic state {state_path}: expected {{\"lanes\": {{...}}}} or {{\"cursor\": <non-negative integer>}}"
    )


def write_state(path: str | Path, cursors: Mapping[str, int]) -> Path:
    state_path = Path(path)
    lanes: dict[str, dict[str, int]] = {}
    for name in sorted(cursors):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("periodic lane names must be non-empty strings")
        value = cursors[name]
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"cursor for lane '{name}' must be a non-negative integer")
        lanes[name] = {"cursor": value}
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"lanes": lanes}, indent=2) + "\n", encoding="utf-8"
    )
    return state_path


@dataclass
class LaneResult:
    """Outcome of one lane during a periodic run."""

    name: str
    queue_length: int
    cursor: int
    next_cursor: int
    batch: list[PeriodicSource]
    saved: list[Path] = field(default_factory=list)
    failures: list[tuple[PeriodicSource, str, str]] = field(default_factory=list)
    dry_run: bool = False
    every_days: int | None = None

    @property
    def all_failed(self) -> bool:
        return bool(self.failures) and not self.saved


@dataclass
class PeriodicResult:
    """Outcome of a periodic run, one ``LaneResult`` per selected lane."""

    lanes: list[LaneResult] = field(default_factory=list)

    @property
    def saved(self) -> list[Path]:
        return [path for lane in self.lanes for path in lane.saved]

    @property
    def failures(self) -> list[tuple[PeriodicSource, str, str]]:
        return [failure for lane in self.lanes for failure in lane.failures]

    @property
    def dry_run(self) -> bool:
        return bool(self.lanes) and all(lane.dry_run for lane in self.lanes)

    @property
    def all_failed(self) -> bool:
        return any(lane.all_failed for lane in self.lanes)

    def lane(self, name: str) -> LaneResult:
        for lane in self.lanes:
            if lane.name == name:
                return lane
        raise KeyError(name)


def _select_lanes(plan: PeriodicPlan, requested: str | Sequence[str] | None) -> list[PeriodicLane]:
    if requested is None:
        return list(plan.lanes)
    names = [requested] if isinstance(requested, str) else list(requested)
    if not names or "all" in names:
        return list(plan.lanes)
    selected: list[PeriodicLane] = []
    seen: set[str] = set()
    for name in names:
        lane = plan.lane(str(name))
        if lane.name not in seen:
            seen.add(lane.name)
            selected.append(lane)
    return selected


def run_periodic(
    plan: PeriodicPlan,
    collections_dir: str | Path,
    state_path: str | Path | None = None,
    *,
    lanes: str | Sequence[str] | None = None,
    batch_size: int | None = None,
    dry_run: bool = False,
    render: Callable[..., list[Path]] | None = None,
    log: Callable[[str], None] = print,
) -> PeriodicResult:
    """Render the next batch of each selected lane and advance its cursor.

    ``lanes`` limits the run to one or more named lanes (default: all lanes);
    ``batch_size`` overrides every selected lane's own step for this run.
    A failing source/preset pair is logged and skipped so one bad TMDb lookup
    does not discard the rest of the batch. A lane's cursor only advances when
    at least one file was rendered; when everything in that lane fails the next
    run retries the same batch.
    """
    collections = Path(collections_dir)
    state = Path(state_path) if state_path is not None else default_state_path(collections)
    override = None if batch_size is None else int(batch_size)
    if override is not None and override < 1:
        raise ValueError("batch_size must be at least 1")
    selected_lanes = _select_lanes(plan, lanes)
    all_cursors = read_state(state, [lane.name for lane in plan.lanes])
    result = PeriodicResult()

    render_fn = render or render_preset
    if set(plan.resolutions) == set(VALID_RESOLUTIONS):
        resolution = "both"
    else:
        resolution = plan.resolutions[0]

    updated = False
    for lane in selected_lanes:
        size = lane.batch_size if override is None else override
        queue = build_queue(lane, collections)
        cursor = all_cursors.get(lane.name, 0)
        batch, next_cursor = select_batch(queue, cursor, size)
        lane_result = LaneResult(
            name=lane.name,
            queue_length=len(queue),
            cursor=cursor,
            next_cursor=next_cursor,
            batch=batch,
            dry_run=dry_run,
            every_days=lane.every_days,
        )
        result.lanes.append(lane_result)
        if dry_run or not batch:
            continue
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
                    lane_result.saved.extend(Path(path) for path in files)
                except SystemExit as exc:
                    message = str(exc).strip().lstrip("?").strip() or "render failed"
                    lane_result.failures.append((source, preset_name, message))
                    log(f"  ! [{lane.name}] {source.label()} [{preset_name}]: {message}")
                except Exception as exc:  # noqa: BLE001 - keep the rest of the batch going
                    message = f"{type(exc).__name__}: {exc}"
                    lane_result.failures.append((source, preset_name, message))
                    log(f"  ! [{lane.name}] {source.label()} [{preset_name}]: {message}")
        if lane_result.saved:
            all_cursors[lane.name] = next_cursor
            updated = True

    if updated:
        final_cursors = {lane.name: all_cursors.get(lane.name, 0) for lane in plan.lanes}
        for name, value in all_cursors.items():
            final_cursors.setdefault(name, value)
        write_state(state, final_cursors)
    return result
