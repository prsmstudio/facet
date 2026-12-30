from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from facet import periodic
from facet.cli import main


def _touch(root: Path, relative: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def _make_collection_dirs(root: Path, category: str, names: list[str]) -> None:
    for name in names:
        (root / category / name).mkdir(parents=True, exist_ok=True)


class PeriodicPlanTests(unittest.TestCase):
    def test_defaults_and_round_trip(self) -> None:
        plan = periodic.PeriodicPlan()
        self.assertEqual(plan.presets, ["t1", "t1_flat", "t2", "t2_flat"])
        self.assertEqual(plan.resolutions, ["1080p", "4k"])
        self.assertEqual(plan.lane_names, ["default"])
        self.assertEqual(plan.lane("default").batch_size, 1)
        self.assertEqual(plan.lane("default").every_days, None)
        self.assertEqual(plan.lane("default").sources, [])

        data = {
            "presets": ["t2", "t2", "t1"],
            "resolutions": ["4K", "4k"],
            "lanes": {
                "fast": {
                    "every_days": 14,
                    "batch_size": 2,
                    "sources": [
                        {"type": "production_company", "id": 41077},
                        {"type": "network", "id": ["49", "8304"]},
                        {"type": "curated", "id": "top_rated"},
                    ],
                },
                "monthly": {
                    "batch_size": 1,
                    "sources": [{"type": "genre", "id": "28"}],
                },
            },
        }
        plan = periodic.PeriodicPlan.from_dict(data)
        self.assertEqual(plan.lane_names, ["fast", "monthly"])
        self.assertEqual(plan.presets, ["t2", "t1"])
        self.assertEqual(plan.resolutions, ["4k"])
        fast = plan.lane("fast")
        self.assertEqual(fast.batch_size, 2)
        self.assertEqual(fast.every_days, 14)
        self.assertEqual(
            [source.label() for source in fast.sources],
            ["company/41077", "network/49 8304", "curated/top_rated"],
        )
        self.assertEqual(fast.sources[0].to_dict(), {"type": "company", "id": "41077"})
        self.assertEqual(
            fast.sources[1].to_dict(), {"type": "network", "id": ["49", "8304"]}
        )
        self.assertEqual(
            fast.sources[2].to_dict(), {"type": "curated", "id": "top_rated"}
        )
        monthly = plan.lane("monthly")
        self.assertEqual(monthly.every_days, None)
        self.assertEqual(monthly.batch_size, 1)
        self.assertEqual([s.label() for s in monthly.sources], ["genre/28"])

        serialized = plan.to_dict()
        self.assertEqual(list(serialized["lanes"]), ["fast", "monthly"])
        self.assertEqual(serialized["lanes"]["fast"]["every_days"], 14)
        self.assertNotIn("every_days", serialized["lanes"]["monthly"])
        restored = periodic.PeriodicPlan.from_dict(serialized)
        self.assertEqual(restored.to_dict(), serialized)

    def test_legacy_top_level_config_becomes_default_lane(self) -> None:
        plan = periodic.PeriodicPlan.from_dict(
            {
                "batch_size": 3,
                "presets": ["t1", "t2"],
                "resolutions": ["4k"],
                "sources": [
                    {"type": "network", "id": "213"},
                    {"type": "curated", "id": "trending"},
                ],
            }
        )
        self.assertEqual(plan.lane_names, ["default"])
        lane = plan.lane("default")
        self.assertEqual(lane.batch_size, 3)
        self.assertEqual(lane.every_days, None)
        self.assertEqual(
            [s.label() for s in lane.sources], ["network/213", "curated/trending"]
        )

        empty = periodic.PeriodicPlan.from_dict({})
        self.assertEqual(empty.lane_names, ["default"])
        self.assertEqual(empty.lane("default").batch_size, 1)
        self.assertEqual(empty.lane("default").sources, [])

    def test_lane_objects_and_mapping_constructor(self) -> None:
        source = periodic.PeriodicSource("network", ("213",))
        lane = periodic.PeriodicLane("fast", batch_size=2, every_days=14, sources=[source])
        plan = periodic.PeriodicPlan(lanes=[lane])
        self.assertEqual(plan.lane("fast").sources[0].label(), "network/213")

        mapping = periodic.PeriodicPlan(
            lanes={
                "fast": periodic.PeriodicLane("ignored", batch_size=2, sources=[source]),
                "monthly": {"batch_size": 1, "every_days": 30, "sources": []},
            }
        )
        self.assertEqual(mapping.lane_names, ["ignored", "monthly"])
        self.assertEqual(mapping.lane("monthly").every_days, 30)

        with self.assertRaises(ValueError):
            periodic.PeriodicPlan(lanes=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicPlan(lanes={})
        with self.assertRaises(ValueError):
            periodic.PeriodicPlan(lanes=[{"sources": []}])
        with self.assertRaises(ValueError):
            periodic.PeriodicPlan(lanes=[lane, periodic.PeriodicLane("fast", sources=[])])
        with self.assertRaises(ValueError):
            periodic.PeriodicPlan(lanes="fast")
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("  ", sources=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", batch_size=0, sources=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", batch_size=True, sources=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", every_days=0, sources=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", every_days=True, sources=[])
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", sources="network/213")
        with self.assertRaises(ValueError):
            periodic.PeriodicLane("fast", sources=["not-an-object"])
        with self.assertRaises(ValueError):
            periodic.PeriodicPlan().lane("missing")

    def test_plan_rejects_unknown_fields_and_bad_shapes(self) -> None:
        base = {
            "batch_size": 1,
            "presets": ["t1"],
            "resolutions": ["1080p"],
            "sources": [{"type": "network", "id": "213"}],
        }
        self.assertEqual(periodic.PeriodicPlan.from_dict(base).lane("default").batch_size, 1)
        self.assertEqual(
            periodic.PeriodicPlan.from_dict({}).to_dict()["lanes"]["default"]["batch_size"],
            1,
        )

        bad_cases: list[tuple[object, str]] = [
            ([], "JSON object"),
            ({"unexpected": True}, "Unknown periodic field"),
            ({"batch_size": 0}, "batch_size"),
            ({"batch_size": -2}, "batch_size"),
            ({"batch_size": True}, "batch_size"),
            ({"batch_size": "4"}, "batch_size"),
            ({"batch_size": 1.5}, "batch_size"),
            ({"presets": []}, "presets"),
            ({"presets": "t1"}, "presets"),
            ({"presets": [""]}, "presets"),
            ({"presets": ["t1", 1]}, "presets"),
            ({"resolutions": []}, "resolutions"),
            ({"resolutions": "4k"}, "resolutions"),
            ({"resolutions": ["1080p", "8k"]}, "resolution"),
            ({"sources": "networks/213-netflix"}, "sources"),
            ({"sources": {}}, "sources"),
            ({"sources": ["213"]}, "object"),
            ({"sources": [{"type": "network"}]}, "needs 'type' and 'id'"),
            ({"sources": [{"id": "213"}]}, "needs 'type' and 'id'"),
            (
                {"sources": [{"type": "network", "id": "213", "extra": 1}]},
                "Unknown periodic source field",
            ),
            ({"sources": [{"type": "network", "id": []}]}, "at least one id"),
            ({"sources": [{"type": "network", "id": "  "}]}, "at least one id"),
            (
                {"sources": [{"type": "network", "id": ["*", "213"]}]},
                "wildcard '*' must be the only id",
            ),
            ({"sources": [{"type": "network", "id": True}]}, "string, number, or list"),
            (
                {"sources": [{"type": "network", "id": {"a": 1}}]},
                "string, number, or list",
            ),
            ({"sources": [{"type": "mdblist", "id": "list"}]}, "Unknown periodic source type"),
            (
                {"sources": [{"type": "curated", "id": ["trending", "popular"]}]},
                "single chart id",
            ),
            ({"lanes": {}}, "non-empty JSON object"),
            ({"lanes": []}, "non-empty JSON object"),
            ({"lanes": "fast"}, "non-empty JSON object"),
            ({"lanes": {"fast": []}}, "must be a JSON object"),
            ({"lanes": {"fast": {"bogus": 1}}}, "Unknown periodic lane field"),
            ({"lanes": {"fast": {"batch_size": 0}}}, "batch_size"),
            ({"lanes": {"fast": {"batch_size": True}}}, "batch_size"),
            ({"lanes": {"fast": {"every_days": 0}}}, "every_days"),
            ({"lanes": {"fast": {"every_days": True}}}, "every_days"),
            ({"lanes": {"fast": {"sources": "nope"}}}, "sources"),
            (
                {"lanes": {"fast": {"sources": [{"type": "network", "id": "1"}]}}, "sources": []},
                "cannot be combined",
            ),
            ({"lanes": {" ": {"sources": []}}}, "lane name"),
            (
                {
                    "lanes": {
                        "fast": {"sources": []},
                        " fast ": {"sources": []},
                    }
                },
                "Duplicate periodic lane name",
            ),
        ]
        for payload, needle in bad_cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError) as ctx:
                    periodic.PeriodicPlan.from_dict(payload)
                self.assertIn(needle, str(ctx.exception))

    def test_load_plan_reads_json_and_checks_presets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = root / "missing.json"
            with self.assertRaises(FileNotFoundError):
                periodic.load_plan(missing)

            invalid = root / "invalid.json"
            invalid.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                periodic.load_plan(invalid)

            legacy = root / "legacy.json"
            legacy.write_text(
                json.dumps(
                    {
                        "batch_size": 3,
                        "presets": ["t2", "t1_flat"],
                        "resolutions": ["4k"],
                        "sources": [{"type": "curated", "id": "trending"}],
                    }
                ),
                encoding="utf-8",
            )
            plan = periodic.load_plan(legacy)
            self.assertEqual(plan.lane_names, ["default"])
            self.assertEqual(plan.lane("default").batch_size, 3)
            self.assertEqual(plan.presets, ["t2", "t1_flat"])
            self.assertEqual(plan.resolutions, ["4k"])
            self.assertEqual(plan.lane("default").sources[0].label(), "curated/trending")

            unknown_preset = root / "unknown-preset.json"
            unknown_preset.write_text(
                json.dumps({"presets": ["t1", "does-not-exist"]}), encoding="utf-8"
            )
            with self.assertRaises(FileNotFoundError):
                periodic.load_plan(unknown_preset)

            # The shipped config parses and points at real presets/sources.
            project_plan = periodic.load_plan()
            self.assertEqual(project_plan.lane_names, ["fast", "monthly"])
            self.assertEqual(project_plan.presets, ["t1", "t1_flat", "t2", "t2_flat"])
            self.assertEqual(project_plan.resolutions, ["1080p", "4k"])
            for preset in project_plan.presets:
                self.assertIn(preset, periodic.DEFAULT_PRESETS)
            fast = project_plan.lane("fast")
            self.assertEqual(fast.batch_size, 4)
            self.assertEqual(fast.every_days, 14)
            self.assertEqual(
                [source.label() for source in fast.sources],
                [
                    "curated/trending",
                    "curated/popular",
                    "curated/top_rated",
                    "curated/upcoming",
                    "network/*",
                ],
            )
            monthly = project_plan.lane("monthly")
            self.assertEqual(monthly.batch_size, 4)
            self.assertEqual(monthly.every_days, 30)
            self.assertEqual(
                [source.label() for source in monthly.sources],
                ["company/*", "genre/*", "provider/*"],
            )

    def test_shipped_lanes_meet_coverage_targets(self) -> None:
        plan = periodic.load_plan()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _make_collection_dirs(
                root, "curated", ["trending", "popular", "top-rated", "upcoming"]
            )
            _make_collection_dirs(
                root, "networks", [f"{1000 + i}-net-{i}" for i in range(34)]
            )
            _make_collection_dirs(
                root, "companies", [f"{2000 + i}-company-{i}" for i in range(36)]
            )
            _make_collection_dirs(
                root, "genres", [f"{3000 + i}-genre-{i}" for i in range(22)]
            )
            _make_collection_dirs(
                root, "providers", [f"{4000 + i}-provider-{i}" for i in range(23)]
            )

            fast = plan.lane("fast")
            fast_queue = periodic.build_queue(fast, root)
            self.assertEqual(len(fast_queue), 4 + 34)
            self.assertEqual([s.label() for s in fast_queue[:5]], [
                "curated/trending",
                "curated/popular",
                "curated/top_rated",
                "curated/upcoming",
                "network/1000",
            ])
            self.assertTrue(all(s.type == "network" for s in fast_queue[4:]))
            self.assertLessEqual(
                periodic.coverage_days(len(fast_queue), fast.batch_size), fast.every_days
            )

            monthly = plan.lane("monthly")
            monthly_queue = periodic.build_queue(monthly, root)
            self.assertEqual(len(monthly_queue), 36 + 22 + 23)
            self.assertEqual(
                [s.type for s in monthly_queue],
                ["company"] * 36 + ["genre"] * 22 + ["provider"] * 23,
            )
            self.assertEqual(monthly_queue[0].label(), "company/2000")
            self.assertEqual(monthly_queue[36].label(), "genre/3000")
            self.assertEqual(monthly_queue[58].label(), "provider/4000")
            self.assertLessEqual(
                periodic.coverage_days(len(monthly_queue), monthly.batch_size),
                monthly.every_days,
            )

    def test_coverage_days(self) -> None:
        self.assertEqual(periodic.coverage_days(0, 4), 0)
        self.assertEqual(periodic.coverage_days(1, 4), 1)
        self.assertEqual(periodic.coverage_days(38, 4), 10)
        self.assertEqual(periodic.coverage_days(81, 4), 21)
        self.assertEqual(periodic.coverage_days(5, 0), 5)


class PeriodicQueueTests(unittest.TestCase):
    def _make_tree(self, root: Path) -> None:
        for relative in [
            "networks/213-netflix/backdrops/t2_4k.jpg",
            "networks/213-movies-netflix/backdrops/t2_4k.jpg",
            "networks/129-a-e/backdrops/t2_4k.jpg",
            "networks/not-an-id/backdrops/t2_4k.jpg",
            "providers/283-crunchyroll/backdrops/t2_4k.jpg",
            "companies/41077-a24/backdrops/t2_4k.jpg",
            "genres/28-action/backdrops/t2_4k.jpg",
            "keywords/9715-coming-of-age/backdrops/t2_4k.jpg",
            "collections/1241-the-lord-of-the-rings/backdrops/t2_4k.jpg",
            "people/287-brad-pitt/backdrops/t2_4k.jpg",
            "curated/trending/backdrops/t2_4k.jpg",
            "curated/top-rated/backdrops/t2_4k.jpg",
            "curated/upcoming/backdrops/t2_4k.jpg",
            "curated/upcoming-movies/backdrops/t2_4k.jpg",
            "mdblist/my-list/backdrops/t2_4k.jpg",
            "letterboxd/the-awesome-sci-fi-list/backdrops/t2_4k.jpg",
            "directors/525-christopher-nolan/backdrops/t2_4k.jpg",
            "studios/lucas-film/backdrops/t2_4k.jpg",
        ]:
            _touch(root, relative)

    def test_discover_sources_maps_folders_to_facet_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(periodic.discover_sources(root), [])
            self._make_tree(root)
            labels = [source.label() for source in periodic.discover_sources(root)]
            self.assertEqual(
                labels,
                [
                    "collection/1241",
                    "company/41077",
                    "curated/top_rated",
                    "curated/trending",
                    "curated/upcoming",
                    "curated/upcoming-movies",
                    "genre/28",
                    "keyword/9715",
                    "network/129",
                    "network/213-movies",
                    "network/213",
                    "person/287",
                    "provider/283",
                ],
            )

    def test_build_queue_prefers_explicit_sources_and_dedupes(self) -> None:
        lane = periodic.PeriodicLane(
            "fast",
            batch_size=1,
            sources=[
                periodic.PeriodicSource("network", ("213",)),
                {"type": "network", "id": "213"},
                {"type": "curated", "id": "trending"},
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root)
            queue = periodic.build_queue(lane, root)
            self.assertEqual(
                [source.label() for source in queue],
                ["network/213", "curated/trending"],
            )

    def test_build_queue_falls_back_to_discovered_collections(self) -> None:
        lane = periodic.PeriodicLane("fast", batch_size=1, sources=[])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(periodic.build_queue(lane, root), [])
            self.assertEqual(periodic.build_queue(lane, None), [])
            _touch(root, "networks/213-netflix/backdrops/t2_4k.jpg")
            _touch(root, "curated/trending/backdrops/t2_4k.jpg")
            queue = periodic.build_queue(lane, root)
            self.assertEqual(
                [source.label() for source in queue],
                ["curated/trending", "network/213"],
            )
            # A single-lane plan is accepted as a convenience.
            plan = periodic.PeriodicPlan(lanes=[lane])
            self.assertEqual(periodic.build_queue(plan, root), queue)
            multi = periodic.PeriodicPlan.from_dict(
                {
                    "lanes": {
                        "fast": {"sources": []},
                        "monthly": {"sources": []},
                    }
                }
            )
            with self.assertRaises(ValueError):
                periodic.build_queue(multi, root)

    def test_build_queue_expands_wildcards_in_place_and_dedupes(self) -> None:
        lane = periodic.PeriodicLane(
            "fast",
            batch_size=4,
            sources=[
                {"type": "network", "id": "213"},
                {"type": "network", "id": "*"},
                {"type": "curated", "id": "*"},
                {"type": "network", "id": "*"},
                {"type": "provider", "id": "*"},
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(
                [s.label() for s in periodic.build_queue(lane, root)],
                ["network/213"],
            )
            empty = periodic.PeriodicLane(
                "fast", sources=[{"type": "network", "id": "*"}]
            )
            self.assertEqual(periodic.build_queue(empty, root), [])
            self.assertEqual(periodic.build_queue(empty, None), [])
            self._make_tree(root)
            labels = [source.label() for source in periodic.build_queue(lane, root)]
            self.assertEqual(
                labels,
                [
                    "network/213",
                    "network/129",
                    "network/213-movies",
                    "curated/top_rated",
                    "curated/trending",
                    "curated/upcoming",
                    "curated/upcoming-movies",
                    "provider/283",
                ],
            )

    def test_select_batch_wraps_and_never_duplicates(self) -> None:
        queue = [
            periodic.PeriodicSource("network", ("1",)),
            periodic.PeriodicSource("network", ("2",)),
            periodic.PeriodicSource("network", ("3",)),
        ]
        batch, next_cursor = periodic.select_batch(queue, 0, 2)
        self.assertEqual([s.ids[0] for s in batch], ["1", "2"])
        self.assertEqual(next_cursor, 2)
        batch, next_cursor = periodic.select_batch(queue, 2, 2)
        self.assertEqual([s.ids[0] for s in batch], ["3", "1"])
        self.assertEqual(next_cursor, 1)
        batch, next_cursor = periodic.select_batch(queue, 5, 1)
        self.assertEqual([s.ids[0] for s in batch], ["3"])
        self.assertEqual(next_cursor, 0)
        batch, next_cursor = periodic.select_batch(queue, 1, 10)
        self.assertEqual([s.ids[0] for s in batch], ["2", "3", "1"])
        self.assertEqual(next_cursor, 1)
        self.assertEqual(periodic.select_batch([], 0, 4), ([], 0))


class PeriodicStateTests(unittest.TestCase):
    def test_state_round_trip_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "nested" / "periodic-state.json"
            self.assertEqual(periodic.read_state(state), {})
            self.assertEqual(
                periodic.default_state_path(Path(tmp) / "collections"),
                Path(tmp) / "periodic-state.json",
            )
            periodic.write_state(state, {"monthly": 2, "fast": 7})
            self.assertEqual(periodic.read_state(state), {"fast": 7, "monthly": 2})
            self.assertEqual(
                json.loads(state.read_text(encoding="utf-8")),
                {"lanes": {"fast": {"cursor": 7}, "monthly": {"cursor": 2}}},
            )
            rendered = state.read_text(encoding="utf-8")
            self.assertLess(rendered.index('"fast"'), rendered.index('"monthly"'))

    def test_read_state_maps_legacy_cursor_to_first_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "periodic-state.json"
            state.write_text('{"cursor": 5}', encoding="utf-8")
            self.assertEqual(periodic.read_state(state, ["fast", "monthly"]), {"fast": 5})
            self.assertEqual(periodic.read_state(state, ["monthly", "fast"]), {"monthly": 5})
            self.assertEqual(periodic.read_state(state), {"default": 5})
            self.assertEqual(
                periodic.read_state(Path(tmp) / "missing.json", ["fast", "monthly"]), {}
            )

    def test_read_state_rejects_bad_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "periodic-state.json"
            for payload in [
                "{bad",
                "[]",
                '{"cursor": -1}',
                '{"cursor": true}',
                '{"cursor": "2"}',
                "{}",
                '{"cursor": 1, "extra": 2}',
                '{"lanes": []}',
                '{"lanes": {"fast": 1}}',
                '{"lanes": {"fast": {}}}',
                '{"lanes": {"fast": {"cursor": -1}}}',
                '{"lanes": {"fast": {"cursor": true}}}',
                '{"lanes": {"fast": {"cursor": 1, "x": 2}}}',
                '{"lanes": {"": {"cursor": 1}}}',
                '{"lanes": {}, "cursor": 1}',
                '{"lanes": {}, "extra": 1}',
            ]:
                with self.subTest(payload=payload):
                    state.write_text(payload, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        periodic.read_state(state)

    def test_write_state_validates_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "periodic-state.json"
            for cursors in [
                {"fast": -1},
                {"fast": True},
                {"fast": "2"},
                {"": 1},
            ]:
                with self.subTest(cursors=cursors):
                    with self.assertRaises(ValueError):
                        periodic.write_state(state, cursors)
            self.assertFalse(state.exists())


class RunPeriodicTests(unittest.TestCase):
    def _plan(self) -> periodic.PeriodicPlan:
        return periodic.PeriodicPlan.from_dict(
            {
                "presets": ["t1", "t2"],
                "resolutions": ["1080p", "4k"],
                "lanes": {
                    "fast": {
                        "every_days": 14,
                        "batch_size": 2,
                        "sources": [
                            {"type": "network", "id": "213"},
                            {"type": "curated", "id": "trending"},
                            {"type": "network", "id": ["49", "8304"]},
                        ],
                    },
                    "monthly": {
                        "every_days": 30,
                        "batch_size": 1,
                        "sources": [
                            {"type": "company", "id": "41077"},
                            {"type": "genre", "id": "28"},
                            {"type": "provider", "id": "283"},
                        ],
                    },
                },
            }
        )

    def _legacy_plan(self, **overrides: object) -> periodic.PeriodicPlan:
        data: dict[str, object] = {
            "batch_size": 2,
            "presets": ["t1", "t2"],
            "resolutions": ["1080p", "4k"],
            "sources": [
                {"type": "network", "id": "213"},
                {"type": "curated", "id": "trending"},
                {"type": "network", "id": ["49", "8304"]},
            ],
        }
        data.update(overrides)
        return periodic.PeriodicPlan.from_dict(data)

    def _fake_renderer(self, calls: list[dict[str, object]]):
        def fake_render(ids, id_type, mdblist_url, preset, *, collections_dir, resolution):
            calls.append(
                {
                    "ids": list(ids),
                    "type": id_type,
                    "url": mdblist_url,
                    "preset": preset.name,
                    "collections_dir": Path(collections_dir),
                    "resolution": resolution,
                }
            )
            out = (
                Path(collections_dir)
                / id_type
                / "-".join(ids)
                / f"{preset.output_stem}_{resolution}.jpg"
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"img")
            return [out]

        return fake_render

    def test_renders_both_lanes_with_independent_cursors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            collections = root / "collections"
            state = root / "periodic-state.json"
            calls: list[dict[str, object]] = []
            logs: list[str] = []
            plan = self._plan()

            result = periodic.run_periodic(
                plan, collections, state, render=self._fake_renderer(calls), log=logs.append
            )
            self.assertEqual([lane.name for lane in result.lanes], ["fast", "monthly"])
            fast = result.lane("fast")
            self.assertEqual(fast.queue_length, 3)
            self.assertEqual([s.label() for s in fast.batch], ["network/213", "curated/trending"])
            self.assertEqual((fast.cursor, fast.next_cursor), (0, 2))
            self.assertEqual(fast.every_days, 14)
            self.assertEqual(len(fast.saved), 4)
            self.assertEqual(fast.failures, [])
            self.assertEqual(len(fast.saved), 4)
            monthly = result.lane("monthly")
            self.assertEqual(monthly.queue_length, 3)
            self.assertEqual([s.label() for s in monthly.batch], ["company/41077"])
            self.assertEqual((monthly.cursor, monthly.next_cursor), (0, 1))
            self.assertEqual(len(monthly.saved), 2)
            self.assertEqual(monthly.failures, [])
            self.assertEqual(len(result.saved), 6)
            self.assertEqual(result.failures, [])
            self.assertEqual(calls[0]["ids"], ["213"])
            self.assertEqual(calls[0]["type"], "network")
            self.assertIsNone(calls[0]["url"])
            self.assertEqual(calls[0]["resolution"], "both")
            self.assertEqual([c["preset"] for c in calls[:2]], ["t1", "t2"])
            self.assertEqual(calls[0]["collections_dir"], collections)
            self.assertEqual(calls[2]["ids"], ["trending"])
            self.assertEqual(calls[4]["type"], "company")
            self.assertEqual(calls[4]["ids"], ["41077"])
            self.assertEqual(
                periodic.read_state(state), {"fast": 2, "monthly": 1}
            )
            self.assertEqual(logs, [])

            calls.clear()
            result = periodic.run_periodic(
                plan, collections, state, render=self._fake_renderer(calls), log=logs.append
            )
            fast = result.lane("fast")
            self.assertEqual(
                [s.label() for s in fast.batch], ["network/49 8304", "network/213"]
            )
            self.assertEqual((fast.cursor, fast.next_cursor), (2, 1))
            self.assertEqual(calls[0]["ids"], ["49", "8304"])
            self.assertEqual(calls[2]["ids"], ["213"])
            monthly = result.lane("monthly")
            self.assertEqual([s.label() for s in monthly.batch], ["genre/28"])
            self.assertEqual((monthly.cursor, monthly.next_cursor), (1, 2))
            self.assertEqual(periodic.read_state(state), {"fast": 1, "monthly": 2})

    def test_lane_selection_and_batch_size_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            collections = root / "collections"
            state = root / "state.json"
            calls: list[dict[str, object]] = []
            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                lanes=["monthly"],
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            self.assertEqual([lane.name for lane in result.lanes], ["monthly"])
            self.assertEqual([c["type"] for c in calls], ["company", "company"])
            self.assertEqual(len(result.saved), 2)
            self.assertEqual(
                periodic.read_state(state),
                {"fast": 0, "monthly": 1},
            )

            calls.clear()
            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                lanes="monthly",
                batch_size=2,
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            monthly = result.lane("monthly")
            self.assertEqual([s.label() for s in monthly.batch], ["genre/28", "provider/283"])
            self.assertEqual((monthly.cursor, monthly.next_cursor), (1, 0))
            self.assertEqual(
                [c["type"] for c in calls],
                ["genre", "genre", "provider", "provider"],
            )
            self.assertEqual(
                periodic.read_state(state),
                {"fast": 0, "monthly": 0},
            )

            calls.clear()
            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                lanes=["monthly", "fast", "monthly", "all"],
                dry_run=True,
                render=self._fake_renderer(calls),
            )
            self.assertEqual([lane.name for lane in result.lanes], ["fast", "monthly"])
            self.assertEqual(calls, [])

            with self.assertRaises(ValueError):
                periodic.run_periodic(
                    self._plan(), collections, state, lanes="nope", dry_run=True
                )
            with self.assertRaises(ValueError):
                periodic.run_periodic(
                    self._plan(), collections, state, batch_size=0, dry_run=True
                )

    def test_single_resolution_and_legacy_plan_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self._legacy_plan(
                batch_size=4, presets=["t1_flat"], resolutions=["4k"]
            )
            calls: list[dict[str, object]] = []
            result = periodic.run_periodic(
                plan,
                root / "collections",
                root / "state.json",
                batch_size=1,
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            lane = result.lane("default")
            self.assertEqual(len(lane.batch), 1)
            self.assertEqual(lane.queue_length, 3)
            self.assertEqual(lane.next_cursor, 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["preset"], "t1_flat")
            self.assertEqual(calls[0]["resolution"], "4k")
            self.assertEqual(periodic.read_state(root / "state.json"), {"default": 1})

            with self.assertRaises(ValueError):
                periodic.run_periodic(
                    plan,
                    root / "collections",
                    root / "state.json",
                    batch_size=0,
                    dry_run=True,
                )

    def test_legacy_state_migrates_to_fast_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            collections = root / "collections"
            state = root / "periodic-state.json"
            state.write_text('{"cursor": 2}', encoding="utf-8")
            calls: list[dict[str, object]] = []
            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                lanes=["monthly"],
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            self.assertEqual([lane.name for lane in result.lanes], ["monthly"])
            # Legacy cursor belongs to the first plan lane (fast), not monthly.
            self.assertEqual(result.lane("monthly").cursor, 0)
            self.assertEqual(
                periodic.read_state(state), {"fast": 2, "monthly": 1}
            )

            # Running both lanes from the legacy state starts fast at index 2.
            state.write_text('{"cursor": 2}', encoding="utf-8")
            calls.clear()
            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            fast = result.lane("fast")
            self.assertEqual(fast.cursor, 2)
            self.assertEqual([s.label() for s in fast.batch], ["network/49 8304", "network/213"])
            self.assertEqual(fast.next_cursor, 1)
            self.assertEqual(periodic.read_state(state), {"fast": 1, "monthly": 1})

    def test_failures_are_skipped_but_good_renders_advance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs: list[str] = []

            def fake_render(ids, id_type, mdblist_url, preset, *, collections_dir, resolution):
                if ids == ["213"]:
                    if preset.name == "t1":
                        raise SystemExit("  ?  No images downloaded.")
                    raise RuntimeError("boom")
                if ids == ["41077"]:
                    raise SystemExit("  ?  No titles found.")
                out = Path(collections_dir) / id_type / "x" / f"{preset.output_stem}_4k.jpg"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"img")
                return [out]

            result = periodic.run_periodic(
                self._plan(),
                root / "collections",
                root / "state.json",
                render=fake_render,
                log=logs.append,
            )
            fast = result.lane("fast")
            monthly = result.lane("monthly")
            self.assertEqual(len(fast.saved), 2)
            self.assertEqual(len(fast.failures), 2)
            self.assertEqual(
                [(source.label(), preset, message) for source, preset, message in fast.failures],
                [
                    ("network/213", "t1", "No images downloaded."),
                    ("network/213", "t2", "RuntimeError: boom"),
                ],
            )
            self.assertEqual(fast.next_cursor, 2)
            self.assertEqual(monthly.saved, [])
            self.assertEqual(len(monthly.failures), 2)
            self.assertEqual(monthly.cursor, 0)
            self.assertEqual(monthly.next_cursor, 1)
            self.assertTrue(monthly.all_failed)
            self.assertTrue(result.all_failed)
            self.assertEqual(len(logs), 4)
            self.assertIn("[fast] network/213 [t1]", logs[0])
            self.assertIn("[monthly] company/41077 [t1]", logs[2])
            # Only the lane that rendered something advances.
            self.assertEqual(periodic.read_state(root / "state.json"), {"fast": 2, "monthly": 0})

    def test_all_failed_keeps_cursor_for_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state.json"
            periodic.write_state(state, {"fast": 2, "monthly": 1})

            def always_fails(*args, **kwargs):
                raise SystemExit("  ?  TMDb request failed")

            result = periodic.run_periodic(
                self._plan(),
                root / "collections",
                state,
                render=always_fails,
                log=lambda message: None,
            )
            self.assertEqual(result.saved, [])
            self.assertEqual(len(result.failures), 6)
            self.assertTrue(result.all_failed)
            self.assertEqual(periodic.read_state(state), {"fast": 2, "monthly": 1})

            # With no prior state file, a fully failed run does not create one.
            missing = root / "missing-state.json"
            periodic.run_periodic(
                self._plan(),
                root / "collections2",
                missing,
                render=always_fails,
                log=lambda message: None,
            )
            self.assertFalse(missing.exists())

    def test_dry_run_empty_queue_and_discovery_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            collections = root / "collections"
            state = root / "periodic-state.json"
            calls: list[dict[str, object]] = []

            result = periodic.run_periodic(
                self._plan(),
                collections,
                state,
                dry_run=True,
                render=self._fake_renderer(calls),
            )
            self.assertTrue(result.dry_run)
            self.assertEqual(calls, [])
            self.assertFalse(state.exists())
            fast = result.lane("fast")
            monthly = result.lane("monthly")
            self.assertEqual(
                [s.label() for s in fast.batch], ["network/213", "curated/trending"]
            )
            self.assertEqual([s.label() for s in monthly.batch], ["company/41077"])
            self.assertEqual(monthly.next_cursor, 1)

            empty_plan = periodic.PeriodicPlan.from_dict(
                {
                    "presets": ["t1"],
                    "resolutions": ["4k"],
                    "lanes": {"default": {"batch_size": 2, "sources": []}},
                }
            )
            result = periodic.run_periodic(
                empty_plan, collections, state, render=self._fake_renderer(calls)
            )
            self.assertEqual(result.lane("default").queue_length, 0)
            self.assertEqual(result.lane("default").batch, [])
            self.assertFalse(state.exists())

            _touch(collections, "networks/213-netflix/backdrops/t2_4k.jpg")
            _touch(collections, "curated/trending/backdrops/t2_4k.jpg")
            result = periodic.run_periodic(
                empty_plan,
                collections,
                state,
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            self.assertEqual(result.lane("default").queue_length, 2)
            self.assertEqual(
                [s.label() for s in result.lane("default").batch],
                ["curated/trending", "network/213"],
            )
            self.assertEqual(periodic.read_state(state), {"default": 0})

    def test_explicit_state_path_and_custom_lane_names(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "elsewhere" / "cursor.json"
            plan = periodic.PeriodicPlan.from_dict(
                {
                    "presets": ["t1"],
                    "resolutions": ["4k"],
                    "lanes": {
                        "chaos": {
                            "batch_size": 1,
                            "sources": [{"type": "network", "id": "213"}],
                        }
                    },
                }
            )
            calls: list[dict[str, object]] = []
            result = periodic.run_periodic(
                plan,
                root / "collections",
                state,
                render=self._fake_renderer(calls),
                log=lambda message: None,
            )
            self.assertEqual(result.lane("chaos").queue_length, 1)
            self.assertEqual(periodic.read_state(state), {"chaos": 0})
            self.assertEqual(
                json.loads(state.read_text(encoding="utf-8")),
                {"lanes": {"chaos": {"cursor": 0}}},
            )


class PeriodicCliTests(unittest.TestCase):
    def _write_config(self, root: Path, **overrides: object) -> Path:
        data: dict[str, object] = {
            "presets": ["t1"],
            "resolutions": ["4k"],
            "lanes": {
                "fast": {
                    "every_days": 14,
                    "batch_size": 1,
                    "sources": [
                        {"type": "network", "id": "213"},
                        {"type": "curated", "id": "trending"},
                    ],
                },
                "monthly": {
                    "every_days": 30,
                    "batch_size": 1,
                    "sources": [
                        {"type": "company", "id": "41077"},
                        {"type": "provider", "id": "283"},
                    ],
                },
            },
        }
        data.update(overrides)
        path = root / "periodic.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_cli_dry_run_lists_lanes_without_key_or_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_config(root)
            collections = root / "collections"
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": ""}):
                with redirect_stdout(out):
                    rc = main(
                        [
                            "periodic",
                            "--config",
                            str(config),
                            "--collections",
                            str(collections),
                            "--dry-run",
                        ]
                    )
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("Periodic [fast] queue: 2 source(s), cursor 0 -> 1", text)
            self.assertIn("Batch (1): network/213", text)
            self.assertIn("Periodic [monthly] queue: 2 source(s), cursor 0 -> 1", text)
            self.assertIn("Batch (1): company/41077", text)
            self.assertFalse((root / "periodic-state.json").exists())
            self.assertFalse(collections.exists())

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(
                    [
                        "periodic",
                        "--config",
                        str(config),
                        "--collections",
                        str(collections),
                        "--lane",
                        "monthly",
                        "--batch-size",
                        "2",
                        "--dry-run",
                    ]
                )
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertNotIn("Periodic [fast]", text)
            self.assertIn(
                "Periodic [monthly] queue: 2 source(s), cursor 0 -> 0", text
            )
            self.assertIn("Batch (2): company/41077, provider/283", text)

    def test_cli_renders_selected_lane_with_fake_renderer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_config(root)
            collections = root / "collections"
            calls: list[tuple[list[str], str, str]] = []

            def fake_render(ids, id_type, mdblist_url, preset, *, collections_dir, resolution):
                calls.append((list(ids), id_type, resolution))
                out = Path(collections_dir) / id_type / "x" / f"{preset.output_stem}_{resolution}.jpg"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"img")
                return [out]

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": "test-key"}):
                with mock.patch("facet.periodic.render_preset", side_effect=fake_render):
                    with redirect_stdout(out):
                        rc = main(
                            [
                                "periodic",
                                "--config",
                                str(config),
                                "--collections",
                                str(collections),
                            ]
                        )
            self.assertEqual(rc, 0)
            self.assertEqual(
                calls,
                [(["213"], "network", "4k"), (["41077"], "company", "4k")],
            )
            self.assertEqual(
                json.loads((root / "periodic-state.json").read_text(encoding="utf-8")),
                {"lanes": {"fast": {"cursor": 1}, "monthly": {"cursor": 1}}},
            )
            text = out.getvalue()
            self.assertIn("Periodic [fast] batch (1 of 2): network/213", text)
            self.assertIn("Periodic [monthly] batch (1 of 2): company/41077", text)
            self.assertEqual(text.count("Rendered 1 file(s)"), 2)
            self.assertEqual(text.count("next cursor 1"), 2)

    def test_cli_explicit_state_path_and_single_render_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_config(root)
            state = root / "elsewhere" / "cursor.json"

            def failing_render(*args, **kwargs):
                raise SystemExit("  ?  No titles found.")

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": "test-key"}):
                with mock.patch("facet.periodic.render_preset", side_effect=failing_render):
                    with redirect_stdout(out):
                        rc = main(
                            [
                                "periodic",
                                "--config",
                                str(config),
                                "--collections",
                                str(root / "collections"),
                                "--state",
                                str(state),
                                "--lane",
                                "fast",
                            ]
                        )
            self.assertEqual(rc, 1)
            self.assertFalse(state.exists())
            text = out.getvalue()
            self.assertIn("Periodic [fast] batch", text)
            self.assertIn("Every render in this batch failed", text)
            self.assertIn("No titles found.", text)

    def test_cli_partial_lane_failure_still_publishes_other_lane(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_config(root)
            state = root / "state.json"

            def fake_render(ids, id_type, mdblist_url, preset, *, collections_dir, resolution):
                if id_type == "company":
                    raise SystemExit("  ?  No titles found.")
                out = Path(collections_dir) / id_type / "x" / f"{preset.output_stem}_{resolution}.jpg"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"img")
                return [out]

            out = io.StringIO()
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": "test-key"}):
                with mock.patch("facet.periodic.render_preset", side_effect=fake_render):
                    with redirect_stdout(out):
                        rc = main(
                            [
                                "periodic",
                                "--config",
                                str(config),
                                "--collections",
                                str(root / "collections"),
                                "--state",
                                str(state),
                            ]
                        )
            self.assertEqual(rc, 1)
            self.assertEqual(
                json.loads(state.read_text(encoding="utf-8")),
                {"lanes": {"fast": {"cursor": 1}, "monthly": {"cursor": 0}}},
            )
            text = out.getvalue()
            self.assertIn("Periodic [fast] batch", text)
            self.assertIn("Periodic [monthly] batch", text)
            self.assertIn("Every render in this batch failed", text)

    def test_cli_missing_key_bad_config_lane_and_batch_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_config(root)
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": ""}):
                with self.assertRaises(SystemExit) as ctx:
                    main(["periodic", "--config", str(config), "--collections", str(root / "c")])
            self.assertIn("TMDB_API_KEY is missing", str(ctx.exception.code))

            with self.assertRaises(SystemExit) as ctx:
                main(
                    [
                        "periodic",
                        "--config",
                        str(config),
                        "--collections",
                        str(root / "c"),
                        "--batch-size",
                        "0",
                        "--dry-run",
                    ]
                )
            self.assertIn("--batch-size must be at least 1", str(ctx.exception.code))

            with self.assertRaises(SystemExit) as ctx:
                main(["periodic", "--config", str(config), "--lane", "nope", "--dry-run"])
            self.assertIn("Unknown periodic lane", str(ctx.exception.code))

            bad = root / "bad.json"
            bad.write_text(
                json.dumps({"batch_size": 2, "sources": [{"type": "nope", "id": "1"}]}),
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit) as ctx:
                main(["periodic", "--config", str(bad), "--dry-run"])
            self.assertIn("Unknown periodic source type", str(ctx.exception.code))

            with self.assertRaises(SystemExit) as ctx:
                main(["periodic", "--config", str(root / "missing.json"), "--dry-run"])
            self.assertIn("Periodic config not found", str(ctx.exception.code))

            empty = root / "empty.json"
            empty.write_text(json.dumps({"sources": []}), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(
                    [
                        "periodic",
                        "--config",
                        str(empty),
                        "--collections",
                        str(root / "no-collections"),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("Periodic [default] queue is empty", out.getvalue())


if __name__ == "__main__":
    unittest.main()
