from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from facet.catalog import build_catalog, write_catalog
from facet.config import Preset, load_preset
from facet.filtering import is_blocked
from facet.layout import _CyclingPool, _UniqueThenCyclePool, build_layout
from facet.pipeline import compose_image, output_dir_for, render_preset, slugify, url_list_source
from facet.render import (
    WARP_MAX_INSET,
    apply_dof,
    apply_gradient,
    perspective_margins,
    perspective_warp,
)
from facet.scoring import score_title
from facet.sources.tmdb import normalize_id_type, parse_media_filter


def _solid_image(color: tuple[int, int, int, int], size: tuple[int, int] = (640, 360)) -> Image.Image:
    img = Image.new("RGBA", size, color)
    ImageDraw.Draw(img).rectangle([8, 8, size[0] - 9, size[1] - 9], outline=(255, 255, 255, 255), width=6)
    return img


def _non_background_pixels(img: Image.Image, background: tuple[int, int, int, int] = (10, 12, 16, 255)) -> int:
    rgb = img.convert("RGB")
    bg = background[:3]
    return sum(1 for px in rgb.getdata() if px != bg)


class PresetTests(unittest.TestCase):
    def test_all_shipped_presets_load(self) -> None:
        for name in ("t1", "t1_flat", "t2", "t2_flat"):
            preset = load_preset(name)
            self.assertEqual(preset.name, name)
            self.assertEqual(preset.output_stem, name)
            self.assertEqual(preset.image_ext, "jpg")

    def test_sparse_director_big_presets_share_canonical_output_stems(self) -> None:
        expected = {
            "t1_big": ("t1", "t1", 760, 200),
            "t1_big_flat": ("t1", "t1_flat", 760, 200),
            "t2_big": ("t2", "t2", 700, 460),
            "t2_big_flat": ("t2", "t2_flat", 700, 460),
        }
        for name, (layout, stem, landscape_w, portrait_w) in expected.items():
            preset = load_preset(name)
            self.assertEqual(preset.name, name)
            self.assertEqual(preset.layout, layout)
            self.assertEqual(preset.output_stem, stem)
            self.assertEqual(preset.landscape_w, landscape_w)
            self.assertEqual(preset.portrait_w, portrait_w)
            self.assertEqual(preset.priority_cutoff, 0.6)
            base = load_preset(stem)
            self.assertEqual(preset.tilt_deg, base.tilt_deg)
            self.assertEqual(preset.offset_x, base.offset_x)
            self.assertEqual(preset.offset_y, base.offset_y)
            self.assertEqual(preset.pov_x, base.pov_x)
            self.assertEqual(preset.pov_y, base.pov_y)
            self.assertEqual(preset.warp_strength, base.warp_strength)

    def test_flat_presets_keep_legacy_tilt_and_pan_without_perspective(self) -> None:
        offsets = {"t1_flat": (170, -80), "t2_flat": (335, 100)}
        for name, (offset_x, offset_y) in offsets.items():
            preset = load_preset(name)
            self.assertEqual(preset.tilt_deg, -10)
            self.assertEqual(preset.offset_x, offset_x)
            self.assertEqual(preset.offset_y, offset_y)
            self.assertEqual(preset.pov_x, 0)
            self.assertEqual(preset.pov_y, 0)
            self.assertEqual(preset.warp_strength, 0)

    def test_perspective_presets_keep_original_camera(self) -> None:
        for name in ("t1", "t2"):
            preset = load_preset(name)
            self.assertEqual(preset.pov_x, 1.0)
            self.assertEqual(preset.pov_y, -1.0)
            self.assertEqual(preset.tilt_deg, -10)
            self.assertEqual(preset.warp_strength, 1.0)

    def test_unknown_field_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Preset.from_dict({"name": "x", "bogus": 1})

    def test_unknown_layout_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Preset(layout="grid")

    def test_accent_override(self) -> None:
        preset = load_preset("t2")
        self.assertEqual(preset.resolved_accent([229, 9, 20]), (229, 9, 20))
        self.assertEqual(preset.resolved_accent(), (20, 60, 80))


class FilteringTests(unittest.TestCase):
    def test_adult_flag_and_blocked_ids(self) -> None:
        self.assertTrue(is_blocked({"id": 1, "adult": True, "vote_count": 100, "popularity": 50}))
        self.assertTrue(is_blocked({"id": 1241752, "vote_count": 100, "popularity": 50, "title": "Whatever"}))

    def test_title_keywords_use_word_boundaries(self) -> None:
        self.assertTrue(is_blocked({"id": 5, "title": "Some Hentai Show", "vote_count": 100, "popularity": 50}))
        # "Java" must not match the JAV keyword, and COVID-19 in an overview must not match code patterns.
        self.assertFalse(
            is_blocked(
                {
                    "id": 6,
                    "title": "Java & Jazz",
                    "overview": "A story set during COVID-19.",
                    "vote_count": 100,
                    "popularity": 50,
                }
            )
        )

    def test_jav_codes_blocked_only_in_titles(self) -> None:
        self.assertTrue(is_blocked({"id": 7, "title": "ABP-123", "vote_count": 100, "popularity": 50}))
        self.assertFalse(
            is_blocked({"id": 8, "title": "A Normal Film", "overview": "Model ABP-123 appears.", "vote_count": 100, "popularity": 50})
        )

    def test_low_engagement_filter(self) -> None:
        self.assertTrue(is_blocked({"id": 9, "title": "Obscure", "vote_count": 3, "popularity": 2}))
        self.assertFalse(is_blocked({"id": 10, "title": "Known", "vote_count": 100, "popularity": 2}))

    def test_explicit_phrases_and_titles_are_blocked(self) -> None:
        cases = [
            ("Erotic Thriller", ""),
            ("Minx", "A feminist makes the world's first erotic magazine for women."),
            ("P-Valley", "Trap music meets film noir in a little-strip-club-that-could."),
            ("Pam & Tommy", "The true story behind the release of the sex tape."),
            ("Secret Diary of a Call Girl", ""),
            ("All the Queen's Men", "She rules a crew of male exotic dancers."),
            ("Californication", "A writer battles sex addiction."),
            ("Some Adult Film", ""),
        ]
        for title, overview in cases:
            with self.subTest(title=title):
                self.assertTrue(
                    is_blocked(
                        {
                            "id": 20,
                            "title": title,
                            "overview": overview,
                            "vote_count": 100,
                            "popularity": 50,
                        }
                    )
                )

    def test_ordinary_romance_and_drama_are_not_false_positives(self) -> None:
        normal = [
            ("Titanic", "A young couple fall in love aboard the Titanic."),
            ("Love Actually", "Eight couples deal with their love lives in London."),
            ("Bridgerton", "Wealth, lust, and betrayal in Regency era England."),
            ("Call Me by Your Name", "Two young men fall in love in Italy."),
            ("Sex Education", "A teenage boy and his therapist mother navigate adolescence."),
            ("Challengers", "A tennis coach becomes entangled in a love triangle."),
        ]
        # Broad tags deliberately excluded from BLOCKED_KEYWORD_IDS.
        broad = [
            {"id": 9840, "name": "romance"},
            {"id": 13059, "name": "prostitution"},
            {"id": 33451, "name": "masturbation"},
            {"id": 1664, "name": "eroticism"},
            {"id": 445, "name": "pornography"},
            {"id": 5593, "name": "pornographic video"},
            {"id": 2699, "name": "fetish"},
            {"id": 199723, "name": "sex trade"},
        ]
        for title, overview in normal:
            with self.subTest(title=title):
                self.assertFalse(
                    is_blocked(
                        {
                            "id": 30,
                            "title": title,
                            "overview": overview,
                            "vote_count": 100,
                            "popularity": 50,
                            "keywords": broad,
                        }
                    )
                )

    def test_blocked_keyword_ids(self) -> None:
        base = {
            "id": 40,
            "title": "Normal Title",
            "overview": "A quiet drama.",
            "vote_count": 100,
            "popularity": 50,
        }
        blocked = [
            207767,  # erotic thriller
            {"id": 158713, "name": "bdsm"},
            "183728",  # sex tape
            {"id": 256466, "name": "erotic"},
            {"id": 256497, "name": "simulated sex"},
            {"id": 195669, "name": "ecchi"},
        ]
        for keyword in blocked:
            with self.subTest(keyword=keyword):
                self.assertTrue(is_blocked(base, keywords=[keyword]))
        # ``item["keywords"]`` is checked when no explicit keywords argument is passed.
        self.assertTrue(is_blocked({**base, "keywords": [{"id": 370789, "name": "nsfw"}]}))

        ignored = [
            9840,
            {"id": 13059, "name": "prostitution"},
            {"id": 9882, "name": "sex"},
            "not-an-id",
            None,
            {"id": True},
        ]
        for keyword in ignored:
            with self.subTest(keyword=keyword):
                self.assertFalse(is_blocked(base, keywords=[keyword]))


class ScoringTests(unittest.TestCase):
    def test_recency_bonus_prefers_newer_releases(self) -> None:
        new = {"id": 1, "popularity": 100, "release_date": "2026-01-01"}
        old = {"id": 2, "popularity": 100, "release_date": "1980-01-01"}
        self.assertGreater(score_title(new, "recency_bonus"), score_title(old, "recency_bonus"))

    def test_sqrt_age_is_gentler_and_handles_missing_dates(self) -> None:
        item = {"id": 1, "popularity": 100, "first_air_date": "2000-05-05"}
        self.assertGreater(score_title(item, "sqrt_age"), 0)
        self.assertLess(score_title(item, "sqrt_age"), score_title(item, "recency_bonus"))
        self.assertEqual(score_title({"id": 2, "popularity": 42}, "sqrt_age"), 42.0)

    def test_unknown_mode_raises(self) -> None:
        with self.assertRaises(ValueError):
            score_title({"id": 1, "popularity": 1, "release_date": "2020-01-01"}, "nope")


class PoolTests(unittest.TestCase):
    def test_cycling_pool_repeats_after_exhaustion(self) -> None:
        pool = _CyclingPool(["a", "b"], ["a", "b"])
        picks = [pool.pick() for _ in range(6)]
        self.assertEqual(set(picks[:2]), {"a", "b"})
        self.assertTrue(all(p is not None for p in picks))
        self.assertEqual(pool.pick(), picks[2])  # wraps around the shuffled cycle

    def test_empty_cycle_returns_none(self) -> None:
        self.assertIsNone(_CyclingPool([], []).pick())

    def test_unique_then_cycle_pool_shares_placed_ids(self) -> None:
        placed: set[int] = set()
        pool = _UniqueThenCyclePool([{"id": 1}, {"id": 2}], placed, [{"id": 1}, {"id": 2}])
        first = [pool.pick(), pool.pick()]
        self.assertEqual([i["id"] for i in first], [1, 2])
        repeats = [pool.pick() for _ in range(10)]
        self.assertTrue(all(item is not None for item in repeats))
        self.assertTrue(all(item["id"] in (1, 2) for item in repeats))

    def test_single_item_pool_still_fills_every_tile(self) -> None:
        pool = _UniqueThenCyclePool([{"id": 1}], set(), [{"id": 1}])
        self.assertEqual([pool.pick() for _ in range(4)], [{"id": 1}] * 4)


class LayoutTests(unittest.TestCase):
    def test_t1_single_image_does_not_crash_or_leave_blank(self) -> None:
        preset = Preset(name="test-t1", layout="t1", pov_x=0, pov_y=0, tilt_deg=0, dof_blur_max=0)
        img = _solid_image((220, 40, 40, 255))
        over, ox, oy = build_layout([img], None, preset, 960, 540, 0.5)
        self.assertEqual(ox, (int(preset.landscape_w * 0.5) + int(preset.gap * 0.5)) * 3)
        self.assertGreater(_non_background_pixels(over), 100_000)

    def test_t1_column_stagger_variant(self) -> None:
        preset = Preset(name="test-col", layout="t1", stagger_axis="column", pov_x=0, pov_y=0, tilt_deg=0)
        imgs = [_solid_image((40, 180, 220, 255)) for _ in range(4)]
        over, _, _ = build_layout(imgs, None, preset, 960, 540, 0.5)
        self.assertGreater(_non_background_pixels(over), 100_000)

    def test_t2_fills_every_slot_even_with_few_titles(self) -> None:
        preset = Preset(name="test-t2", layout="t2", pov_x=0, pov_y=0, tilt_deg=0)
        land = [{"id": i, "img": _solid_image((30 * i, 120, 200, 255))} for i in (1, 2)]
        port = [{"id": i, "img": _solid_image((200, 60 * i, 120, 255), (400, 600))} for i in (1, 2)]
        over, _, _ = build_layout(land, port, preset, 960, 540, 0.5)
        # The old T2 bug returned an empty grid once the shared unique list was exhausted.
        self.assertGreater(_non_background_pixels(over), 150_000)

    def test_t2_requires_portraits_argument(self) -> None:
        with self.assertRaises(ValueError):
            build_layout([], None, Preset(layout="t2"), 960, 540, 0.5)


class RenderTests(unittest.TestCase):
    def test_flat_perspective_crops_without_warping(self) -> None:
        img = _solid_image((12, 90, 180, 255), (1400, 800))
        preset = Preset(name="flat", layout="t1", pov_x=0, pov_y=0, tilt_deg=0, offset_x=0, offset_y=0)
        out = perspective_warp(img, 100, 50, 960, 540, preset)
        self.assertEqual(out.size, (960, 540))
        self.assertEqual(out.getpixel((400, 200))[:3], (12, 90, 180))

    def test_perspective_mode_returns_requested_size(self) -> None:
        img = _solid_image((90, 20, 160, 255), (1400, 800))
        preset = Preset(name="t", layout="t2", pov_x=1.0, pov_y=-1.0, tilt_deg=-10)
        out = perspective_warp(img, 100, 50, 960, 540, preset)
        self.assertEqual(out.size, (960, 540))

    def test_perspective_margins_cover_the_preimage_and_flat_has_none(self) -> None:
        flat = Preset(name="flat", pov_x=0, pov_y=0)
        self.assertEqual(perspective_margins(1920, 1080, flat), (0, 0, 0, 0))
        tilted = Preset(name="t", pov_x=1.0, pov_y=-1.0, warp_strength=1.0)
        left, right, top, bottom = perspective_margins(1920, 1080, tilted)
        self.assertGreater(left, right)
        self.assertGreater(bottom, top)
        self.assertGreater(top, 0)
        self.assertGreater(left, 0.8 * 1920)
        self.assertLess(WARP_MAX_INSET, 0.5)

    def test_full_perspective_keystone_fills_every_corner(self) -> None:
        tiles = [
            _solid_image((40 + i * 17, 120 + i * 9, 200 - i * 11, 255))
            for i in range(6)
        ]
        cards = [{"id": i, "img": img} for i, img in enumerate(tiles)]
        for layout in ("t1", "t2"):
            preset = Preset(
                name=f"fill-{layout}",
                layout=layout,
                pov_x=1.0,
                pov_y=-1.0,
                warp_strength=1.0,
                dof_blur_max=0,
            )
            out = compose_image(
                tiles,
                cards if layout == "t2" else None,
                preset,
                640,
                360,
                640 / 1920,
                show_gradient=False,
            )
            rgb = out.convert("RGB")
            for corner in ((0, 0), (639, 0), (639, 359), (0, 359)):
                r, g, b = rgb.getpixel(corner)
                self.assertNotEqual((r, g, b), (0, 0, 0), (layout, corner))
                self.assertNotEqual((r, g, b), (10, 12, 16), (layout, corner))

    def test_tile_cache_matches_direct_tile_rendering(self) -> None:
        from facet.layout import _TileCache
        from facet.tiles import make_tile

        img = _solid_image((180, 60, 90, 255), (400, 225))
        cache = _TileCache()
        for opacity in (1.0, 0.999, 0.5, 0.0):
            direct = make_tile(img, 120, 90, 8, 400, opacity)
            cached = cache.get(img, 120, 90, 8, 400, opacity)
            self.assertEqual(direct.tobytes(), cached.tobytes())

    def test_gradient_overlay_can_be_disabled(self) -> None:
        img = Image.new("RGBA", (64, 36), (100, 100, 100, 255))
        self.assertIs(apply_gradient(img, (255, 0, 0), show_gradient=False), img)


class ComposeImageTests(unittest.TestCase):
    def test_compose_image_matches_stepwise_pipeline(self) -> None:
        preset = Preset(
            name="flat",
            layout="t1",
            pov_x=0,
            pov_y=0,
            tilt_deg=0,
            offset_x=0,
            offset_y=0,
            warp_strength=0,
            dof_blur_max=0,
            landscape_w=400,
        )
        imgs = [
            _solid_image((220, 40, 40, 255)),
            _solid_image((40, 180, 80, 255)),
            _solid_image((50, 80, 220, 255)),
        ]
        width, height, scale = 480, 270, 0.25
        out = compose_image(imgs, None, preset, width, height, scale, show_gradient=True)
        over, ox, oy = build_layout(list(imgs), None, preset, width, height, scale)
        warped = perspective_warp(over, ox, oy, width, height, preset)
        dof = apply_dof(warped, preset, scale=scale)
        expected = apply_gradient(dof, preset.resolved_accent(), True)
        self.assertEqual(out.size, (width, height))
        self.assertEqual(out.tobytes(), expected.tobytes())

        plain = compose_image(imgs, None, preset, width, height, scale, show_gradient=False)
        self.assertEqual(plain.tobytes(), dof.tobytes())
        self.assertNotEqual(plain.tobytes(), out.tobytes())

        red = compose_image(imgs, None, preset, width, height, scale, show_gradient=True, accent_override=(255, 0, 0))
        blue = compose_image(imgs, None, preset, width, height, scale, show_gradient=True, accent_override=(0, 0, 255))
        self.assertNotEqual(red.tobytes(), blue.tobytes())

    def test_compose_image_t2_falls_back_when_one_side_is_missing(self) -> None:
        preset = Preset(
            name="t2",
            layout="t2",
            pov_x=0,
            pov_y=0,
            tilt_deg=0,
            offset_x=0,
            offset_y=0,
            warp_strength=0,
            dof_blur_max=0,
        )
        land = [
            _solid_image((200, 60, 40, 255)),
            _solid_image((40, 140, 220, 255)),
        ]
        ports = [
            {"id": i + 1, "img": _solid_image((40 + 50 * i, 80, 160, 255), (200, 300))}
            for i in range(2)
        ]
        only_ports = compose_image([], ports, preset, 480, 270, 0.25)
        only_land = compose_image(land, [], preset, 480, 270, 0.25)
        for image in (only_ports, only_land):
            self.assertEqual(image.size, (480, 270))
            self.assertGreater(_non_background_pixels(image.convert("RGBA")), 1000)


class CatalogTests(unittest.TestCase):
    def _make_tree(self, root: Path) -> None:
        files = {
            "networks/213-netflix/backdrops/t1_flat_4k.jpg": b"x",
            "networks/213-netflix/backdrops/t2_1080p.png": b"x",
            "networks/213-netflix/backdrops/custom_v2_4k.jpg": b"x",
            "networks/213-netflix/logos/color/a.png": b"x",
            "networks/213-netflix/cards/transparent/c.png": b"x",
            "networks/44-movies-only-film/backdrops/t2_4k.jpg": b"x",
            "curated/popular/backdrops/t1_4k.jpg": b"x",
            "genres/28-action/backdrops/t1_4k.jpg": b"x",
            "studios/lucas-film/backdrops/t2_4k.jpg": b"x",
            "empty-category/empty-item/backdrops/readme.txt": b"x",
        }
        for rel, payload in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)

    def test_build_catalog_indexes_assets_and_filters_unknown_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root)
            catalog = build_catalog(root, "https://cdn.example.com/facet@main/")
            self.assertEqual(catalog["studio"], "PRSM Studio")
            self.assertEqual(catalog["schema_version"], 1)
            self.assertEqual(catalog["base_url"], "https://cdn.example.com/facet@main")

            by_key = {f"{i['category']}/{i['id']}": i for i in catalog["items"]}
            self.assertNotIn("empty-category/empty-item", by_key)
            self.assertEqual(catalog["counts"]["items"], 5)
            self.assertEqual(catalog["counts"]["by_category"]["networks"], 2)
            self.assertEqual(catalog["counts"]["by_category"]["studios"], 1)

            netflix = by_key["networks/213-netflix"]
            self.assertEqual(netflix["tmdb_id"], 213)
            self.assertEqual(netflix["slug"], "netflix")
            self.assertEqual(netflix["name"], "Netflix")
            self.assertEqual(netflix["type"], "network")
            # Known variants stay in stable order; custom variants follow, resolutions 4k before 1080p.
            self.assertEqual(list(netflix["assets"]["backdrops"]), ["t1_flat", "t2", "custom_v2"])
            self.assertEqual(
                netflix["assets"]["backdrops"]["t1_flat"]["4k"],
                "https://cdn.example.com/facet@main/networks/213-netflix/backdrops/t1_flat_4k.jpg?v=2d711642",
            )
            self.assertEqual(
                netflix["assets"]["logos"]["color"],
                ["https://cdn.example.com/facet@main/networks/213-netflix/logos/color/a.png?v=2d711642"],
            )
            self.assertEqual(
                netflix["assets"]["cards"]["transparent"],
                ["https://cdn.example.com/facet@main/networks/213-netflix/cards/transparent/c.png?v=2d711642"],
            )

            curated = by_key["curated/popular"]
            self.assertIsNone(curated["tmdb_id"])
            self.assertEqual(curated["name"], "Popular")

            movie_only = by_key["networks/44-movies-only-film"]
            self.assertEqual(movie_only["tmdb_id"], 44)
            self.assertEqual(movie_only["media"], "movies")
            self.assertEqual(movie_only["slug"], "only-film")

            self.assertEqual(catalog["counts"]["backdrops"], 7)

    def test_catalog_versions_change_with_file_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root)
            asset = root / "networks/213-netflix/backdrops/t1_flat_4k.jpg"

            def urls(catalog: dict) -> tuple[str, str]:
                items = {f"{i['category']}/{i['id']}": i for i in catalog["items"]}
                return (
                    items["networks/213-netflix"]["assets"]["backdrops"]["t1_flat"]["4k"],
                    items["curated/popular"]["assets"]["backdrops"]["t1"]["4k"],
                )

            first_netflix, first_curated = urls(build_catalog(root, "https://cdn.example.com"))
            self.assertTrue(first_netflix.endswith("?v=2d711642"))
            self.assertTrue(first_curated.endswith("?v=2d711642"))

            asset.write_bytes(b"changed")
            second_netflix, second_curated = urls(build_catalog(root, "https://cdn.example.com"))
            self.assertNotEqual(first_netflix, second_netflix)
            # Untouched assets keep their version so browser caches stay warm.
            self.assertEqual(first_curated, second_curated)

    def test_write_catalog_writes_root_and_site_copies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root / "collections")
            catalog = build_catalog(root / "collections", "https://cdn.example.com")
            paths = write_catalog(catalog, root / "catalog.json", site_dir=root / "site")
            self.assertEqual(len(paths), 2)
            self.assertEqual(json.loads((root / "catalog.json").read_text(encoding="utf-8")), catalog)
            self.assertEqual(json.loads((root / "site" / "catalog.json").read_text(encoding="utf-8")), catalog)

    def test_missing_collections_dir_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            build_catalog(Path("does-not-exist-anywhere"), "https://cdn.example.com")

    def test_tracked_only_skips_untracked_local_assets(self) -> None:
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root / "collections")
            subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
            tracked = [
                "collections/networks/213-netflix/backdrops/t1_flat_4k.jpg",
                "collections/networks/213-netflix/logos/color/a.png",
                "collections/curated/popular/backdrops/t1_4k.jpg",
            ]
            subprocess.run(["git", "-C", str(root), "add", "--", *tracked], check=True)
            catalog = build_catalog(
                root / "collections", "https://cdn.example.com", tracked_only=True
            )
            by_key = {f"{i['category']}/{i['id']}": i for i in catalog["items"]}
            self.assertEqual(list(by_key), ["networks/213-netflix", "curated/popular"])
            netflix = by_key["networks/213-netflix"]
            self.assertEqual(list(netflix["assets"]["backdrops"]), ["t1_flat"])
            blob = subprocess.check_output(
                ["git", "-C", str(root), "hash-object", "collections/networks/213-netflix/backdrops/t1_flat_4k.jpg"],
                text=True,
            ).strip()
            self.assertEqual(
                netflix["assets"]["backdrops"]["t1_flat"]["4k"],
                f"https://cdn.example.com/networks/213-netflix/backdrops/t1_flat_4k.jpg?v={blob[:8]}",
            )
            self.assertEqual(list(netflix["assets"]["logos"]), ["color"])
            self.assertEqual(netflix["assets"]["cards"], {})
            self.assertEqual(catalog["counts"]["backdrops"], 2)
            self.assertEqual(catalog["counts"]["logos"], 1)
            self.assertEqual(catalog["counts"]["cards"], 0)

            # Unstaged edits must hash the worktree bytes, not reuse the stale blob ID.
            (root / "collections/networks/213-netflix/backdrops/t1_flat_4k.jpg").write_bytes(b"changed")
            updated = build_catalog(
                root / "collections", "https://cdn.example.com", tracked_only=True
            )
            items = {f"{i['category']}/{i['id']}": i for i in updated["items"]}
            self.assertEqual(list(items), ["networks/213-netflix", "curated/popular"])
            self.assertEqual(
                items["networks/213-netflix"]["assets"]["backdrops"]["t1_flat"]["4k"],
                "https://cdn.example.com/networks/213-netflix/backdrops/t1_flat_4k.jpg"
                f"?v={hashlib.sha256(b'changed').hexdigest()[:8]}",
            )

    def test_build_catalog_indexes_keyword_and_collection_categories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "keywords/9715-superhero/backdrops/t1_4k.jpg": b"x",
                "collections/1241-harry-potter-collection/backdrops/t2_1080p.png": b"x",
                "people/287-brad-pitt/backdrops/t1_flat_1080p.jpg": b"x",
            }
            for rel, payload in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            catalog = build_catalog(root, "https://cdn.example.com/collections")
            by_key = {f"{i['category']}/{i['id']}": i for i in catalog["items"]}
            self.assertEqual(by_key["keywords/9715-superhero"]["type"], "keyword")
            self.assertEqual(by_key["keywords/9715-superhero"]["tmdb_id"], 9715)
            self.assertEqual(by_key["collections/1241-harry-potter-collection"]["type"], "collection")
            self.assertEqual(by_key["people/287-brad-pitt"]["type"], "person")
            self.assertEqual(catalog["counts"]["by_category"], {"collections": 1, "keywords": 1, "people": 1})
            self.assertEqual(catalog["counts"]["backdrops"], 3)

    def test_build_catalog_indexes_directors_and_letterboxd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "directors/525-christopher-nolan/backdrops/t1_4k.jpg": b"n",
                "directors/525-christopher-nolan/backdrops/t2_flat_1080p.jpg": b"n2",
                "letterboxd/the-awesome-sci-fi-list/backdrops/t1_1080p.jpg": b"l",
            }
            for rel, payload in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
            catalog = build_catalog(root, "https://cdn.example.com/collections")
            by_key = {f"{i['category']}/{i['id']}": i for i in catalog["items"]}

            director = by_key["directors/525-christopher-nolan"]
            self.assertEqual(director["type"], "director")
            self.assertEqual(director["tmdb_id"], 525)
            self.assertEqual(director["slug"], "christopher-nolan")
            self.assertEqual(director["name"], "Christopher Nolan")
            self.assertEqual(list(director["assets"]["backdrops"]), ["t1", "t2_flat"])

            letterboxd = by_key["letterboxd/the-awesome-sci-fi-list"]
            self.assertEqual(letterboxd["type"], "letterboxd")
            self.assertIsNone(letterboxd["tmdb_id"])
            self.assertEqual(letterboxd["slug"], "the-awesome-sci-fi-list")
            self.assertEqual(letterboxd["name"], "The Awesome Sci Fi List")
            self.assertEqual(catalog["counts"]["by_category"], {"directors": 1, "letterboxd": 1})
            # Category order follows the gallery categories: directors before letterboxd.
            categories = [item["category"] for item in catalog["items"]]
            self.assertEqual(categories, ["directors", "letterboxd"])

    def test_tracked_only_requires_git_worktree(self) -> None:
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_tree(root)
            with self.assertRaises(RuntimeError):
                build_catalog(root, "https://cdn.example.com", tracked_only=True)


class PipelineHelperTests(unittest.TestCase):
    def test_slugify(self) -> None:
        self.assertEqual(slugify("HBO Max & Friends!"), "hbo-max-friends")
        self.assertEqual(slugify("A24"), "a24")

    def test_parse_media_filter(self) -> None:
        self.assertEqual(parse_media_filter("28-tv"), ("28-tv", "28", False, True))
        self.assertEqual(parse_media_filter("213-movies"), ("213-movies", "213", True, False))
        self.assertEqual(parse_media_filter("213"), ("213", "213", False, False))

    def test_normalize_id_type(self) -> None:
        self.assertEqual(normalize_id_type("production_company"), "company")
        self.assertEqual(normalize_id_type("Network"), "network")
        self.assertEqual(normalize_id_type(None), "")

    def test_output_dir_variants(self) -> None:
        base = Path("collections-root")
        self.assertEqual(
            output_dir_for(["popular"], "curated", base),
            base / "curated" / "popular" / "backdrops",
        )
        # Keep unit tests offline: entity-name resolution is mocked for entity paths.
        with mock.patch("facet.pipeline.resolve_entity_name", return_value=""):
            self.assertEqual(
                output_dir_for(["28"], "genre", base),
                base / "genres" / "28-unknown" / "backdrops",
            )
            self.assertEqual(
                output_dir_for(["8"], "provider", base),
                base / "providers" / "8-unknown" / "backdrops",
            )
            self.assertEqual(
                output_dir_for(["99999"], "network", base),
                base / "networks" / "99999-unknown" / "backdrops",
            )
        self.assertEqual(
            output_dir_for(None, None, base, mdblist_label="My Cool List!"),
            base / "mdblist" / "my-cool-list" / "backdrops",
        )
        self.assertEqual(
            output_dir_for(None, None, base, letterboxd_label="The Awesome Sci-Fi List"),
            base / "letterboxd" / "the-awesome-sci-fi-list" / "backdrops",
        )
        self.assertEqual(output_dir_for(["213"], "network", base, output_override="custom/out"), Path("custom/out"))

    def test_output_dir_resolves_entity_name(self) -> None:
        with mock.patch("facet.pipeline.resolve_entity_name", return_value="Netflix"):
            self.assertEqual(
                output_dir_for(["213"], "network", Path("collections-root")),
                Path("collections-root") / "networks" / "213-netflix" / "backdrops",
            )
        with mock.patch("facet.pipeline.resolve_entity_name", return_value="A24"):
            self.assertEqual(
                output_dir_for(["41077"], "production_company", Path("collections-root")),
                Path("collections-root") / "companies" / "41077-a24" / "backdrops",
            )

    def test_output_dir_new_categories(self) -> None:
        base = Path("collections-root")
        cases = [
            ("9715", "keyword", "Superhero", "keywords", "9715-superhero"),
            ("1241", "collection", "Harry Potter Collection", "collections", "1241-harry-potter-collection"),
            ("287", "person", "Brad Pitt", "people", "287-brad-pitt"),
            ("525", "director", "Christopher Nolan", "directors", "525-christopher-nolan"),
        ]
        for raw_id, id_type, name, folder, leaf in cases:
            with mock.patch("facet.pipeline.resolve_entity_name", return_value=name):
                self.assertEqual(
                    output_dir_for([raw_id], id_type, base),
                    base / folder / leaf / "backdrops",
                )

    def test_url_list_source_detects_letterboxd_and_mdblist(self) -> None:
        self.assertEqual(url_list_source("https://letterboxd.com/me/list/favourites/"), "letterboxd")
        self.assertEqual(url_list_source("me/list/favourites"), "letterboxd")
        self.assertEqual(url_list_source("https://mdblist.com/lists/me/favourites"), "mdblist")
        self.assertEqual(url_list_source("me/favourites"), "mdblist")
        with self.assertRaises(ValueError):
            url_list_source("https://example.com/not-a-list")

    def test_render_preset_dispatches_letterboxd_without_mdblist_key(self) -> None:
        preset = load_preset("t1")
        preset.fetch_count = 4
        captured: dict[str, object] = {}

        def fake_fetch(url: str, count: int, sort: str | None = None):
            captured.update(url=url, count=count, sort=sort)
            return "my_list", [("movie", {"id": 329865, "title": "Arrival"})]

        def fake_save(image, path, **kwargs):
            target = Path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"img")
            return target

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"TMDB_API_KEY": "test-key"}, clear=True
        ), mock.patch(
            "facet.pipeline.fetch_letterboxd_items", side_effect=fake_fetch
        ), mock.patch(
            "facet.pipeline.resolve_image", return_value=_solid_image((20, 40, 60, 255), (320, 180))
        ), mock.patch(
            "facet.pipeline.compose_image", return_value=_solid_image((20, 40, 60, 255), (1920, 1080))
        ), mock.patch(
            "facet.pipeline.save_image", side_effect=fake_save
        ), mock.patch("facet.pipeline.fetch_mdblist_items", side_effect=AssertionError("MDBList not used")):
            saved = render_preset(
                None,
                None,
                "https://letterboxd.com/me/list/my-list/",
                preset,
                collections_dir=tmp,
                resolution="1080p",
            )

        self.assertEqual(captured, {"url": "https://letterboxd.com/me/list/my-list/", "count": 4, "sort": "score.desc"})
        self.assertEqual(len(saved), 1)
        self.assertEqual(
            Path(saved[0]),
            Path(tmp) / "letterboxd" / "my-list" / "backdrops" / "t1_1080p.jpg",
        )

        with mock.patch.dict(os.environ, {"TMDB_API_KEY": "test-key"}, clear=True):
            with self.assertRaisesRegex(SystemExit, "Could not parse MDBList URL"):
                render_preset(None, None, "https://example.com/nope", preset, collections_dir="unused")


if __name__ == "__main__":
    unittest.main()
