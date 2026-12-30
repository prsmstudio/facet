from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from facet import directors
from facet.cli import main

CURATED_NAMES = [
    "Alfred Hitchcock",
    "Brian De Palma",
    "Christopher Nolan",
    "David Fincher",
    "David Lynch",
    "Denis Villeneuve",
    "Francis Ford Coppola",
    "Greta Gerwig",
    "Guillermo del Toro",
    "James Cameron",
    "John Carpenter",
    "Martin Scorsese",
    "Paul Thomas Anderson",
    "Peter Jackson",
    "Quentin Tarantino",
    "Ridley Scott",
    "Spike Lee",
    "Stanley Kubrick",
    "Steven Spielberg",
    "Wes Anderson",
]


class DirectorManifestTests(unittest.TestCase):
    def _write_manifest(self, root: Path, payload: object) -> Path:
        path = root / "directors.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_shipped_manifest_has_the_cleaned_director_names(self) -> None:
        self.assertEqual(directors.load_directors(), CURATED_NAMES)
        raw = json.loads((directors.project_root() / "directors.json").read_text(encoding="utf-8"))
        self.assertEqual(set(raw), {"directors"})
        for name in raw["directors"]:
            self.assertNotIn("source", name.lower())
            self.assertNotIn("poster", name.lower())
            self.assertNotIn("+", name)

    def test_manifest_validation_and_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                directors.load_directors(root / "missing.json")

            bad_json = root / "bad.json"
            bad_json.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not valid JSON"):
                directors.load_directors(bad_json)

            for payload in ([], {"directors": []}, {"directors": [""]}, {"directors": [1]}):
                with self.subTest(payload=payload):
                    with self.assertRaises(ValueError):
                        directors.load_directors(self._write_manifest(root, payload))

            unknown = self._write_manifest(root, {"directors": ["A"], "extra": True})
            with self.assertRaisesRegex(ValueError, "Unknown directors field"):
                directors.load_directors(unknown)

            deduped = self._write_manifest(
                root, {"directors": ["  Wes   Anderson ", "wes anderson", "Greta Gerwig"]}
            )
            self.assertEqual(directors.load_directors(deduped), ["Wes Anderson", "Greta Gerwig"])


class ResolveDirectorTests(unittest.TestCase):
    def test_prefers_exact_directing_match_then_falls_back(self) -> None:
        rows = [
            {"id": 1, "name": "Christopher Nolan", "known_for_department": "Acting"},
            {"id": 525, "name": "Christopher Nolan", "known_for_department": "Directing"},
            {"id": 999, "name": "Christopher Nolan Jr.", "known_for_department": "Directing"},
        ]
        with mock.patch("facet.directors._tmdb", return_value={"results": rows}) as tmdb:
            self.assertEqual(directors.resolve_director("Christopher Nolan")["id"], 525)
        tmdb.assert_called_once_with(
            "/search/person", {"query": "Christopher Nolan", "page": 1}, verbose=False
        )

        fallback = [
            {"id": 3, "name": "Nickname", "known_for_department": "Acting"},
            {"id": 2, "name": "Someone Else", "known_for_department": "Directing"},
        ]
        with mock.patch("facet.directors._tmdb", return_value={"results": fallback}):
            self.assertEqual(directors.resolve_director("Christopher Nolan")["id"], 2)

        with mock.patch("facet.directors._tmdb", return_value={"results": []}):
            with self.assertRaisesRegex(ValueError, "Could not resolve director"):
                directors.resolve_director("Nobody At All")


class RenderDirectorsTests(unittest.TestCase):
    def _fake_resolve(self, name: str) -> dict[str, object]:
        table = {
            "Christopher Nolan": {"id": 525, "name": "Christopher Nolan"},
            "Wes Anderson": {"id": 5655, "name": "Wes Anderson"},
        }
        if name not in table:
            raise ValueError(f"Could not resolve director {name!r} on TMDb")
        return table[name]

    def _name_for(self, raw_id: str, *_args: object) -> str:
        return {"525": "Christopher Nolan", "5655": "Wes Anderson"}[raw_id]

    def test_renders_each_preset_into_director_folder_and_keeps_going(self) -> None:
        calls: list[tuple[list[str], str, object, str, str, str]] = []

        def fake_render(ids, id_type, list_url, preset, *, collections_dir, resolution):
            calls.append(
                (list(ids), id_type, list_url, preset.name, resolution, str(collections_dir))
            )
            if ids == ["525"] and preset.name == "t1":
                raise SystemExit("  ✗  No images downloaded.")
            out_dir = directors.output_dir_for(ids, id_type, collections_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            sizes = ("4k", "1080p") if resolution == "both" else (resolution,)
            saved = []
            for size in sizes:
                out = out_dir / f"{preset.output_stem}_{size}.jpg"
                out.write_bytes(b"img")
                saved.append(out)
            return saved

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "facet.pipeline.resolve_entity_name", side_effect=self._name_for
        ):
            result = directors.render_directors(
                ["Christopher Nolan", "Missing Person", "Wes Anderson"],
                collections_dir=tmp,
                presets=("t1", "t2_flat"),
                resolution="both",
                render=fake_render,
                resolve=self._fake_resolve,
                count_titles=lambda _person_id: 40,
                log=lambda _message: None,
            )
            saved = [path.relative_to(tmp).as_posix() for path in result.saved]
            self.assertEqual(
                saved,
                [
                    "directors/525-christopher-nolan/backdrops/t2_flat_4k.jpg",
                    "directors/525-christopher-nolan/backdrops/t2_flat_1080p.jpg",
                    "directors/5655-wes-anderson/backdrops/t1_4k.jpg",
                    "directors/5655-wes-anderson/backdrops/t1_1080p.jpg",
                    "directors/5655-wes-anderson/backdrops/t2_flat_4k.jpg",
                    "directors/5655-wes-anderson/backdrops/t2_flat_1080p.jpg",
                ],
            )
            self.assertEqual(
                result.failures,
                [
                    ("Christopher Nolan", "t1", "No images downloaded."),
                    ("Missing Person", "", "Could not resolve director 'Missing Person' on TMDb"),
                ],
            )
            self.assertEqual(result.skipped, [])
            self.assertEqual(set(result.resolved), {"Christopher Nolan", "Wes Anderson"})
            self.assertEqual(len(calls), 4)
            self.assertTrue(all(call[1] == "director" and call[2] is None for call in calls))
            self.assertFalse(result.all_failed)

    def test_only_missing_skips_preset_with_both_resolutions_present(self) -> None:
        rendered: list[str] = []

        def fake_render(ids, id_type, list_url, preset, *, collections_dir, resolution):
            rendered.append(preset.name)
            out_dir = directors.output_dir_for(ids, id_type, collections_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            sizes = ("4k", "1080p") if resolution == "both" else (resolution,)
            saved = []
            for size in sizes:
                out = out_dir / f"{preset.output_stem}_{size}.jpg"
                out.write_bytes(b"img")
                saved.append(out)
            return saved

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "facet.pipeline.resolve_entity_name", side_effect=self._name_for
        ):
            out_dir = Path(tmp) / "directors" / "525-christopher-nolan" / "backdrops"
            out_dir.mkdir(parents=True)
            for res in ("4k", "1080p"):
                (out_dir / f"t1_{res}.jpg").write_bytes(b"existing")
            result = directors.render_directors(
                ["Christopher Nolan"],
                collections_dir=tmp,
                presets=("t1", "t2"),
                resolution="both",
                only_missing=True,
                render=fake_render,
                resolve=self._fake_resolve,
                count_titles=lambda _person_id: 40,
                log=lambda _message: None,
            )
        self.assertEqual(result.skipped, ["Christopher Nolan/t1"])
        self.assertEqual(rendered, ["t2"])
        self.assertEqual(len(result.saved), 2)

    def test_sparse_directors_switch_to_big_presets_with_canonical_stems(self) -> None:
        calls: list[tuple[str, str]] = []
        logs: list[str] = []

        def fake_render(ids, id_type, list_url, preset, *, collections_dir, resolution):
            calls.append((ids[0], preset.name))
            out_dir = directors.output_dir_for(ids, id_type, collections_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            sizes = ("4k", "1080p") if resolution == "both" else (resolution,)
            saved = []
            for size in sizes:
                out = out_dir / f"{preset.output_stem}_{size}.jpg"
                out.write_bytes(b"img")
                saved.append(out)
            return saved

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "facet.pipeline.resolve_entity_name", side_effect=self._name_for
        ):
            result = directors.render_directors(
                ["Christopher Nolan", "Wes Anderson"],
                collections_dir=tmp,
                presets=("t1", "t1_flat", "t2", "t2_flat"),
                render=fake_render,
                resolve=self._fake_resolve,
                count_titles=lambda person_id: 5 if person_id == "525" else 22,
                log=logs.append,
            )
            saved = [path.relative_to(tmp).as_posix() for path in result.saved]
        self.assertEqual(
            calls,
            [
                ("525", "t1_big"),
                ("525", "t1_big_flat"),
                ("525", "t2_big"),
                ("525", "t2_big_flat"),
                ("5655", "t1_big"),
                ("5655", "t1_big_flat"),
                ("5655", "t2_big"),
                ("5655", "t2_big_flat"),
            ],
        )
        self.assertIn("directors/525-christopher-nolan/backdrops/t1_4k.jpg", saved)
        self.assertIn("directors/525-christopher-nolan/backdrops/t2_flat_1080p.jpg", saved)
        self.assertIn("directors/5655-wes-anderson/backdrops/t1_flat_4k.jpg", saved)
        self.assertTrue(any("5 directed title(s) - using big landscape look" in line for line in logs))

    def test_count_failure_falls_back_to_standard_presets(self) -> None:
        calls: list[str] = []

        def fake_render(ids, id_type, list_url, preset, *, collections_dir, resolution):
            calls.append(preset.name)
            return []

        def boom(_person_id: str) -> int:
            raise RuntimeError("TMDb down")

        with tempfile.TemporaryDirectory() as tmp, mock.patch(
            "facet.pipeline.resolve_entity_name", side_effect=self._name_for
        ):
            result = directors.render_directors(
                ["Christopher Nolan"],
                collections_dir=tmp,
                presets=("t1", "t2_flat"),
                render=fake_render,
                resolve=self._fake_resolve,
                count_titles=boom,
                log=lambda _message: None,
            )
        self.assertEqual(calls, ["t1", "t2_flat"])
        self.assertEqual(result.failures, [])


class DirectorCliTests(unittest.TestCase):
    def _write_manifest(self, root: Path) -> Path:
        path = root / "directors.json"
        path.write_text(
            json.dumps({"directors": ["Christopher Nolan", "Wes Anderson"]}), encoding="utf-8"
        )
        return path

    def test_cli_dry_run_and_name_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config = self._write_manifest(Path(tmp))
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["directors", "--config", str(config), "--dry-run"])
            self.assertEqual(rc, 0)
            text = out.getvalue()
            self.assertIn("Curated directors (2): Christopher Nolan, Wes Anderson", text)
            self.assertIn("Presets: t1, t1_flat, t2, t2_flat", text)

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(
                    ["directors", "--config", str(config), "--name", "wes anderson", "--dry-run"]
                )
            self.assertEqual(rc, 0)
            self.assertIn("Curated directors (1): Wes Anderson", out.getvalue())

            with self.assertRaisesRegex(SystemExit, "not in the manifest"):
                main(["directors", "--config", str(config), "--name", "Nobody", "--dry-run"])

    def test_cli_requires_key_and_forwards_options(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = self._write_manifest(root)
            collections = root / "collections"
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": ""}, clear=False):
                with self.assertRaisesRegex(SystemExit, "TMDB_API_KEY is missing"):
                    main(["directors", "--config", str(config), "--collections", str(collections)])

            fake = directors.DirectorResult(saved=[Path("x.jpg")])
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": "key"}, clear=False), mock.patch(
                "facet.directors.render_directors", return_value=fake
            ) as render:
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(
                        [
                            "directors",
                            "--config",
                            str(config),
                            "--collections",
                            str(collections),
                            "--preset",
                            "t1",
                            "--preset",
                            "t1_flat",
                            "--res",
                            "4k",
                            "--missing",
                        ]
                    )
            self.assertEqual(rc, 0)
            render.assert_called_once_with(
                ["Christopher Nolan", "Wes Anderson"],
                collections_dir=collections,
                presets=["t1", "t1_flat"],
                resolution="4k",
                only_missing=True,
            )
            self.assertIn("Rendered 1 file(s)", out.getvalue())

            failed = directors.DirectorResult(failures=[("X", "t1", "boom")])
            with mock.patch.dict(os.environ, {"TMDB_API_KEY": "key"}, clear=False), mock.patch(
                "facet.directors.render_directors", return_value=failed
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = main(["directors", "--config", str(config), "--preset", "t1"])
            self.assertEqual(rc, 1)
            self.assertIn("1 failed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
