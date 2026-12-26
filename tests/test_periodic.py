from __future__ import annotations

import copy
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


class PeriodicPlanTests(unittest.TestCase):
    def test_defaults_and_round_trip(self) -> None:
        plan = periodic.PeriodicPlan()
        self.assertEqual(plan.batch_size, 1)
        self.assertEqual(plan.presets, ["t1", "t1_flat", "t2", "t2_flat"])
        self.assertEqual(plan.resolutions, ["1080p", "4k"])
        self.assertEqual(plan.sources, [])

        data = {
            "batch_size": 2,
            "presets": ["t2", "t2", "t1"],
            "resolutions": ["4K", "4k"],
            "sources": [
                {"type": "production_company", "id": 41077},
                {"type": "network", "id": ["49", "8304"]},
                {"type": "curated", "id": "top_rated"},
            ],
        }
        plan = periodic.PeriodicPlan.from_dict(data)
        self.assertEqual(plan.batch_size, 2)
        self.assertEqual(plan.presets, ["t2", "t1"])
        self.assertEqual(plan.resolutions, ["4k"])
        self.assertEqual(
            [source.label() for source in plan.sources],
            ["company/41077", "network/49 8304", "curated/top_rated"],
        )
        self.assertEqual(plan.sources[0].to_dict(), {"type": "company", "id": "41077"})
        self.assertEqual(
            plan.sources[1].to_dict(), {"type": "network", "id": ["49", "8304"]}
        )
        self.assertEqual(plan.to_dict()["sources"][2], {"type": "curated", "id": "top_rated"})

        restored = periodic.PeriodicPlan.from_dict(plan.to_dict())
        self.assertEqual(restored.to_dict(), plan.to_dict())

    def test_plan_rejects_unknown_fields_and_bad_shapes(self) -> None:
        base = {
            "batch_size": 1,
            "presets": ["t1"],
            "resolutions": ["1080p"],
            "sources": [{"type": "network", "id": "213"}],
        }
        self.assertEqual(periodic.PeriodicPlan.from_dict(base).batch_size, 1)
        self.assertEqual(periodic.PeriodicPlan.from_dict({}).to_dict()["batch_size"], 1)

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
            ({"sources": [{"type": "network", "id": "213", "extra": 1}]}, "Unknown periodic source field"),
            ({"sources": [{"type": "network", "id": []}]}, "at least one id"),
            ({"sources": [{"type": "network", "id": "  "}]}, "at least one id"),
            ({"sources": [{"type": "network", "id": ["*", "213"]}]}, "wildcard '*' must be the only id"),
            ({"sources": [{"type": "network", "id": True}]}, "string, number, or list"),
            ({"sources": [{"type": "network", "id": {"a": 1}}]}, "string, number, or list"),
            ({"sources": [{"type": "mdblist", "id": "list"}]}, "Unknown periodic source type"),
            ({"sources": [{"type": "curated", "id": ["trending", "popular"]}]}, "single chart id"),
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

            good = root / "periodic.json"
            good.write_text(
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
            plan = periodic.load_plan(good)
            self.assertEqual(plan.batch_size, 3)
            self.assertEqual(plan.presets, ["t2", "t1_flat"])
            self.assertEqual(plan.resolutions, ["4k"])
            self.assertEqual(plan.sources[0].label(), "curated/trending")

            unknown_preset = root / "unknown-preset.json"
            unknown_preset.write_text(
                json.dumps({"presets": ["t1", "does-not-exist"]}), encoding="utf-8"
            )
            with self.assertRaises(FileNotFoundError):
                periodic.load_plan(unknown_preset)

            # The shipped config parses and points at real presets/sources.
            project_plan = periodic.load_plan()
            self.assertGreaterEqual(project_plan.batch_size, 1)
            self.assertTrue(project_plan.sources)
            self.assertIn(("network", ("*",)), [source.key for source in project_plan.sources])
            for preset in project_plan.presets:
                self.assertIn(preset, periodic.DEFAULT_PRESETS)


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
        plan = periodic.PeriodicPlan(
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
            queue = periodic.build_queue(plan, root)
            self.assertEqual(
                [source.label() for source in queue],
                ["network/213", "curated/trending"],
            )

    def test_build_queue_falls_back_to_discovered_collections(self) -> None:
        plan = periodic.PeriodicPlan(batch_size=1, sources=[])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(periodic.build_queue(plan, root), [])
            self.assertEqual(periodic.build_queue(plan, None), [])
            _touch(root, "networks/213-netflix/backdrops/t2_4k.jpg")
            _touch(root, "curated/trending/backdrops/t2_4k.jpg")
            queue = periodic.build_queue(plan, root)
            self.assertEqual(
                [source.label() for source in queue],
                ["curated/trending", "network/213"],
            )

    def test_build_queue_expands_wildcards_in_place_and_dedupes(self) -> None:
        plan = periodic.PeriodicPlan(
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
                [s.label() for s in periodic.build_queue(plan, root)],
                ["network/213"],
            )
            empty = periodic.PeriodicPlan(
                sources=[{"type": "network", "id": "*"}]
            )
            self.assertEqual(periodic.build_queue(empty, root), [])
            self.assertEqual(periodic.build_queue(empty, None), [])
            self._make_tree(root)
            labels = [source.label() for source in periodic.build_queue(plan, root)]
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
    def test_cursor_round_trip_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "nested" / "periodic-state.json"
            self.assertEqual(periodic.read_cursor(state), 0)
            self.assertEqual(
                periodic.default_state_path(Path(tmp) / "collections"),
                Path(tmp) / "periodic-state.json",
            )
            periodic.write_cursor(state, 7)
            self.assertEqual(periodic.read_cursor(state), 7)
            self.assertEqual(json.loads(state.read_text(encoding="utf-8")), {"cursor": 7})

    def test_read_cursor_rejects_bad_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "periodic-state.json"
            for payload in ["{bad", "[]", '{"cursor": -1}', '{"cursor": true}', '{"cursor": "2"}', "{}"]:
                with self.subTest(payload=payload):
                    state.write_text(payload, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        periodic.read_cursor(state)


class RunPeriodicTests(unittest.TestCase):
    def _plan(self, **overrides: object) -> periodic.PeriodicPlan:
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

    def test_renders_batch_advances_cursor_and_wraps(self) -> None:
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
            self.assertEqual(result.queue_length, 3)
            self.assertEqual([s.label() for s in result.batch], ["network/213", "curated/trending"])
            self.assertEqual((result.cursor, result.next_cursor), (0, 2))
            self.assertEqual(len(result.saved), 4)
            self.assertEqual(result.failures, [])
            self.assertEqual(calls[0]["ids"], ["213"])
            self.assertEqual(calls[0]["type"], "network")
            self.assertIsNone(calls[0]["url"])
            self.assertEqual(calls[0]["resolution"], "both")
            self.assertEqual([c["preset"] for c in calls[:2]], ["t1", "t2"])
            self.assertEqual(calls[0]["collections_dir"], collections)
            self.assertEqual(calls[2]["ids"], ["trending"])
            self.assertEqual(calls[2]["type"], "curated")
            self.assertEqual(periodic.read_cursor(state), 2)
            self.assertEqual(logs, [])

            calls.clear()
            result = periodic.run_periodic(
                plan, collections, state, render=self._fake_renderer(calls), log=logs.append
            )
            self.assertEqual(
                [s.label() for s in result.batch], ["network/49 8304", "network/213"]
            )
            self.assertEqual((result.cursor, result.next_cursor), (2, 1))
            self.assertEqual(calls[0]["ids"], ["49", "8304"])
            self.assertEqual(calls[0]["type"], "network")
            self.assertEqual(calls[2]["ids"], ["213"])
            self.assertEqual(periodic.read_cursor(state), 1)

    def test_single_resolution_and_batch_size_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = self._plan(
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
            self.assertEqual(len(result.batch), 1)
            self.assertEqual(result.queue_length, 3)
            self.assertEqual(result.next_cursor, 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["preset"], "t1_flat")
            self.assertEqual(calls[0]["resolution"], "4k")
            self.assertEqual(periodic.read_cursor(root / "state.json"), 1)

            with self.assertRaises(ValueError):
                periodic.run_periodic(
                    plan,
                    root / "collections",
                    root / "state.json",
                    batch_size=0,
                    dry_run=True,
                )

    def test_failures_are_skipped_but_good_renders_advance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs: list[str] = []

            def fake_render(ids, id_type, mdblist_url, preset, *, collections_dir, resolution):
                if ids == ["213"]:
                    if preset.name == "t1":
                        raise SystemExit("  ?  No images downloaded.")
                    raise RuntimeError("boom")
                out = Path(collections_dir) / "curated" / "trending" / "t2_4k.jpg"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"img")
                return [out]

            result = periodic.run_periodic(
                self._plan(presets=["t1", "t2"], resolutions=["4k"]),
                root / "collections",
                root / "state.json",
                render=fake_render,
                log=logs.append,
            )
            self.assertEqual(len(result.saved), 2)
            self.assertEqual(len(result.failures), 2)
            self.assertEqual(
                [(source.label(), preset, message) for source, preset, message in result.failures],
                [
                    ("network/213", "t1", "No images downloaded."),
                    ("network/213", "t2", "RuntimeError: boom"),
                ],
            )
            self.assertEqual(periodic.read_cursor(root / "state.json"), 2)
            self.assertEqual(len(logs), 2)
            self.assertIn("network/213 [t1]", logs[0])
            self.assertIn("network/213 [t2]", logs[1])
            self.assertTrue(
                all(
                    "curated/trending/t2_4k.jpg" in str(path).replace("\\", "/")
                    for path in result.saved
                )
            )

    def test_all_failed_keeps_cursor_for_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state.json"
            periodic.write_cursor(state, 2)

            def always_fails(*args, **kwargs):
                raise SystemExit("  ?  TMDb request failed")

            result = periodic.run_periodic(
                self._plan(presets=["t1"], resolutions=["1080p"]),
                root / "collections",
                state,
                render=always_fails,
                log=lambda message: None,
            )
            self.assertEqual(result.saved, [])
            self.assertEqual(len(result.failures), 2)
            self.assertEqual(periodic.read_cursor(state), 2)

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
            self.assertEqual([s.label() for s in result.batch], ["network/213", "curated/trending"])

            empty_plan = periodic.PeriodicPlan(batch_size=2, presets=["t1"], resolutions=["4k"], sources=[])
            result = periodic.run_periodic(
                empty_plan, collections, state, render=self._fake_renderer(calls)
            )
            self.assertEqual(result.queue_length, 0)
            self.assertEqual(result.batch, [])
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
            self.assertEqual(result.queue_length, 2)
            self.assertEqual(
                [s.label() for s in result.batch], ["curated/trending", "network/213"]
            )
            self.assertEqual(periodic.read_cursor(state), 0)


class PeriodicCliTests(unittest.TestCase):
    def _write_config(self, root: Path, **overrides: object) -> Path:
        data: dict[str, object] = {
            "batch_size": 1,
            "presets": ["t1"],
            "resolutions": ["4k"],
            "sources": [
                {"type": "network", "id": "213"},
                {"type": "curated", "id": "trending"},
            ],
        }
        data.update(overrides)
        path = root / "periodic.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_cli_dry_run_lists_batch_without_key_or_state(self) -> None:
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
            self.assertIn("Periodic queue: 2 source(s), cursor 0 -> 1", text)
            self.assertIn("Batch (1): network/213", text)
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
                        "--batch-size",
                        "2",
                        "--dry-run",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertIn("Batch (2): network/213, curated/trending", out.getvalue())

    def test_cli_renders_with_fake_renderer_and_updates_state(self) -> None:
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
            self.assertEqual(calls, [(["213"], "network", "4k")])
            self.assertEqual(
                json.loads((root / "periodic-state.json").read_text(encoding="utf-8")),
                {"cursor": 1},
            )
            text = out.getvalue()
            self.assertIn("Periodic batch (1 of 2): network/213", text)
            self.assertIn("Rendered 1 file(s)", text)
            self.assertIn("next cursor 1", text)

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
                            ]
                        )
            self.assertEqual(rc, 1)
            self.assertFalse(state.exists())
            text = out.getvalue()
            self.assertIn("Every render in this batch failed", text)
            self.assertIn("No titles found.", text)

    def test_cli_missing_key_bad_config_and_batch_size(self) -> None:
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

            bad = root / "bad.json"
            bad.write_text(json.dumps({"batch_size": 2, "sources": [{"type": "nope", "id": "1"}]}), encoding="utf-8")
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
            self.assertIn("Periodic queue is empty", out.getvalue())


if __name__ == "__main__":
    unittest.main()
