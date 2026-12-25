from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

from facet.cli import _build_parser
from facet.config import Preset, load_preset
from facet.sources.mdblist import fetch_mdblist_items
from facet.sources.tmdb import fetch_titles, resolve_entity_name, search_entities
from facet.studio.models import SourceRequest
from facet.studio.recipes import delete_recipe, list_recipes, recipe_id_for, save_recipe
from facet.studio.sources import (
    PreparedSource,
    SourceError,
    SourceSpec,
    build_source_spec,
    prepare_source,
    search_sources,
)


def _solid_image(color: tuple[int, int, int, int], size: tuple[int, int] = (320, 180)) -> Image.Image:
    img = Image.new("RGBA", size, color)
    ImageDraw.Draw(img).rectangle([6, 6, size[0] - 7, size[1] - 7], outline=(255, 255, 255, 255), width=4)
    return img


def _item(item_id: int, popularity: float, **extra: object) -> dict[str, object]:
    return {
        "id": item_id,
        "title": f"Title {item_id}",
        "popularity": popularity,
        "backdrop_path": f"/backdrop-{item_id}.jpg",
        "poster_path": f"/poster-{item_id}.jpg",
        **extra,
    }


class TmdbSourceTests(unittest.TestCase):
    def test_keyword_uses_discover_and_person_uses_combined_credits(self) -> None:
        calls: list[tuple[str, dict[str, object]]] = []
        movie_pages = {
            1: [_item(1, 50), _item(2, 90), _item(3, 30, adult=True), _item(4, 25, backdrop_path=None, poster_path=None)],
            2: [_item(5, 70)],
        }
        tv_pages = {
            1: [
                {**_item(10, 60), "name": "Show 10", "first_air_date": "2020-01-01"},
                {**_item(11, 80), "name": "Show 11", "first_air_date": "2021-01-01"},
            ]
        }
        credits = {
            "cast": [
                {**_item(101, 40), "media_type": "movie", "title": "Cast Film"},
                {**_item(10, 60), "media_type": "tv", "name": "Show 10"},
                {**_item(102, 200, backdrop_path=None, poster_path=None), "media_type": "movie"},
                {"id": 103, "media_type": "person", "name": "Self"},
            ],
            "crew": [
                {**_item(104, 80), "media_type": "movie", "title": "Crew Film"},
                {**_item(105, 10), "media_type": "movie", "title": "Crew Low"},
                {**_item(10, 60), "media_type": "tv", "name": "Show 10"},
            ],
        }

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            params = dict(params or {})
            calls.append((endpoint, params))
            if verbose:
                raise AssertionError("Studio/source lookups should be quiet")
            page = int(params.get("page", 1))
            if endpoint == "/discover/movie":
                return {"results": movie_pages.get(page, [])}
            if endpoint == "/discover/tv":
                return {"results": tv_pages.get(page, [])}
            if endpoint == "/person/287/combined_credits":
                return credits
            return {}

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("9715", "keyword", 4, verbose=False)

        self.assertEqual([item["id"] for _, item in rows], [2, 11, 5, 10])
        discover = [params for endpoint, params in calls if endpoint == "/discover/movie"]
        self.assertTrue(discover)
        self.assertTrue(all(p["with_keywords"] == "9715" for p in discover))
        tv_call = next(params for endpoint, params in calls if endpoint == "/discover/tv")
        self.assertEqual(tv_call["with_keywords"], "9715")

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            all_media = fetch_titles("287", "person", 8, verbose=False)
        self.assertEqual(
            [(kind, item["id"]) for kind, item in all_media],
            [("movie", 104), ("movie", 101), ("movie", 105), ("tv", 10)],
        )
        self.assertEqual({endpoint for endpoint, _ in calls}, {"/person/287/combined_credits"})

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            movies_only = fetch_titles("287-movies", "person", 4, verbose=False)
        self.assertEqual([kind for kind, _ in movies_only], ["movie", "movie", "movie"])
        self.assertEqual([item["id"] for _, item in movies_only], [104, 101, 105])
        self.assertEqual({endpoint for endpoint, _ in calls}, {"/person/287/combined_credits"})

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            tv_only = fetch_titles("287-tv", "person", 4, verbose=False)
        self.assertEqual([(kind, item["id"]) for kind, item in tv_only], [("tv", 10)])
        self.assertEqual({endpoint for endpoint, _ in calls}, {"/person/287/combined_credits"})

    def test_collection_is_films_only_and_sorted(self) -> None:
        collection_calls: list[tuple[str, dict[str, object]]] = []
        parts = [
            {"id": 1, "title": "First", "popularity": 5, "backdrop_path": "/a.jpg"},
            {"id": 2, "title": "Second", "popularity": 10, "poster_path": "/b.jpg"},
            {"id": 3, "title": "No art", "popularity": 99},
        ]

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            collection_calls.append((endpoint, params or {}))
            if endpoint == "/collection/1241":
                return {"name": "Harry Potter Collection", "parts": parts}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("1241", "collection", 8, verbose=False)
            self.assertEqual(resolve_entity_name("1241", "collection"), "Harry Potter Collection")
            self.assertEqual(fetch_titles("1241-tv", "collection", 8, verbose=False), [])

        self.assertEqual([(kind, item["id"]) for kind, item in rows], [("movie", 2), ("movie", 1)])
        self.assertEqual(rows[0][1]["media_type"], "movie")
        # The -tv request must not even ask TMDb for the collection.
        self.assertEqual(sum(1 for endpoint, _ in collection_calls if endpoint == "/collection/1241"), 2)

    def test_watch_region_is_used_for_providers(self) -> None:
        calls: list[tuple[str, dict[str, object]]] = []

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            params = dict(params or {})
            calls.append((endpoint, params))
            if endpoint in ("/discover/tv", "/discover/movie"):
                return {"results": []}
            if endpoint in ("/watch/providers/tv", "/watch/providers/movie"):
                return {
                    "results": [
                        {"provider_id": 8, "provider_name": "Netflix", "display_priority": 1},
                        {"provider_id": 9, "provider_name": "Amazon Prime Video", "display_priority": 2},
                    ]
                }
            return {}

        with mock.patch("facet.sources.tmdb.WATCH_REGION", "GB"), mock.patch(
            "facet.sources.tmdb._tmdb", side_effect=fake_tmdb
        ):
            fetch_titles("8", "provider", 4, verbose=False)
            self.assertEqual(resolve_entity_name("8", "provider"), "Netflix")
            results = search_entities("provider", "net", limit=3)

        discover_calls = [params for endpoint, params in calls if endpoint.startswith("/discover/")]
        self.assertGreaterEqual(len(discover_calls), 2)
        self.assertEqual(
            {endpoint for endpoint, _ in calls if endpoint.startswith("/discover/")},
            {"/discover/tv", "/discover/movie"},
        )
        self.assertTrue(all(params["watch_region"] == "GB" for params in discover_calls))
        provider_calls = [
            params for endpoint, params in calls if endpoint.startswith("/watch/providers/")
        ]
        self.assertTrue(provider_calls)
        self.assertTrue(all(params["watch_region"] == "GB" for params in provider_calls))
        self.assertEqual(results, [{"id": "8", "name": "Netflix", "subtitle": "Streaming provider · ID 8"}])

    def test_resolve_new_entity_names(self) -> None:
        mapping = {
            "/keyword/9715": {"name": "superhero"},
            "/person/287": {"name": "Brad Pitt"},
        }

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            return mapping.get(endpoint, {})

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            self.assertEqual(resolve_entity_name("9715", "keyword"), "superhero")
            self.assertEqual(resolve_entity_name("287", "person"), "Brad Pitt")
            self.assertEqual(resolve_entity_name("unknown", "curated"), "unknown")
            self.assertEqual(resolve_entity_name("upcoming_movies", "curated"), "upcoming-movies")

    def test_search_entities_shapes_subtitles_and_limits(self) -> None:
        endpoints: list[tuple[str, dict[str, object]]] = []

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            endpoints.append((endpoint, dict(params or {})))
            if endpoint == "/search/keyword":
                return {"results": [{"id": 9715, "name": "superhero"}]}
            if endpoint == "/search/company":
                return {"results": [{"id": 41077, "name": "A24", "origin_country": "US"}]}
            if endpoint == "/search/collection":
                return {"results": [{"id": 1241, "name": "Harry Potter Collection"}]}
            if endpoint == "/search/person":
                return {
                    "results": [
                        {
                            "id": 287,
                            "name": "Brad Pitt",
                            "known_for_department": "Acting",
                            "known_for": [{"title": "Fight Club"}, {"name": "Some Show"}, {"title": "Ignored"}],
                        }
                    ]
                }
            if endpoint in ("/genre/movie/list", "/genre/tv/list"):
                if endpoint.endswith("movie/list"):
                    return {"genres": [{"id": 28, "name": "Action"}, {"id": 18, "name": "Drama"}]}
                return {"genres": [{"id": 18, "name": "Drama"}, {"id": 10759, "name": "Action & Adventure"}]}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            keywords = search_entities("keyword", "super", limit=8)
            companies = search_entities("company", "a24")
            collections = search_entities("collection", "harry")
            people = search_entities("person", "brad")
            genres = search_entities("genre", "action")
            all_genres = search_entities("genre", "", limit=3)
            missing = search_entities("company", "")

        self.assertEqual(keywords, [{"id": "9715", "name": "superhero", "subtitle": "Keyword"}])
        self.assertEqual(companies[0]["id"], "41077")
        self.assertIn("Studio / company", companies[0]["subtitle"])
        self.assertEqual(collections[0]["subtitle"], "Movie collection")
        self.assertEqual(people[0]["id"], "287")
        self.assertIn("Acting", people[0]["subtitle"])
        self.assertIn("Fight Club, Some Show", people[0]["subtitle"])
        self.assertNotIn("Ignored", people[0]["subtitle"])
        self.assertEqual([row["id"] for row in genres], ["28", "10759"])
        self.assertEqual(len(all_genres), 3)
        self.assertEqual(missing, [])
        self.assertTrue(any(endpoint == "/search/keyword" for endpoint, _ in endpoints))
        self.assertTrue(any(params.get("query") == "harry" for endpoint, params in endpoints if endpoint == "/search/collection"))

    def test_search_entities_curated_and_network(self) -> None:
        top = search_entities("curated", "top")
        self.assertEqual(top[0]["id"], "top_rated")
        self.assertEqual(len(search_entities("curated", "")), 4)
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=AssertionError("network has no search")):
            self.assertEqual(search_entities("network", "Netflix"), [])

    def test_fetch_mdblist_resolves_imdb_ids_and_keeps_order(self) -> None:
        responses = {
            "user": [
                {"id": 7, "slug": "my-list", "name": "My List"},
            ],
            "items": [
                {"imdb_id": "tt1", "mediatype": "movie"},
                {"imdb_id": "tt2", "mediatype": "show"},
                {"imdb_id": "tt3", "mediatype": "movie"},
                {"imdb_id": "", "mediatype": "movie"},
                {"imdb_id": "tt4", "mediatype": "movie"},
                {"imdb_id": "tt5", "mediatype": "movie"},
            ],
        }

        class FakeResponse:
            def __init__(self, payload: object) -> None:
                self._payload = payload

            def raise_for_status(self) -> None:
                return None

            def json(self) -> object:
                return self._payload

        def fake_get(url: str, params: dict[str, object] | None = None, timeout: int = 0) -> FakeResponse:
            if url.endswith("/user/me"):
                return FakeResponse(responses["user"])
            if url.endswith("/lists/7/items"):
                self.assertEqual(params.get("sort"), "imdbrating")
                self.assertEqual(params.get("order"), "desc")
                return FakeResponse(responses["items"])
            raise AssertionError(f"Unexpected URL {url}")

        tmdb_calls: list[str] = []

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            if verbose:
                raise AssertionError("MDBList resolution should stay quiet")
            tmdb_calls.append(endpoint)
            imdb_id = endpoint.rsplit("/", 1)[-1]
            table = {
                "tt1": ("movie", {"movie_results": [_item(101, 10)]}),
                "tt2": ("tv", {"tv_results": [{**_item(102, 20), "name": "Show 102"}]}),
                "tt3": ("movie", {"movie_results": [_item(103, 30, adult=True)]}),
                "tt4": ("movie", {"movie_results": [_item(104, 40, backdrop_path=None, poster_path=None)]}),
                "tt5": ("movie", {"movie_results": [_item(105, 50)]}),
            }
            return table.get(imdb_id, (None, {}))[1]

        with mock.patch("facet.sources.mdblist.requests.get", side_effect=fake_get), mock.patch(
            "facet.sources.mdblist._tmdb", side_effect=fake_tmdb
        ):
            label, rows = fetch_mdblist_items(
                "https://mdblist.com/lists/me/my-list", count=3, sort="imdbrating.desc"
            )

        self.assertEqual(label, "my_list")
        self.assertEqual([(kind, item["id"]) for kind, item in rows], [("movie", 101), ("tv", 102), ("movie", 105)])


class SourceSpecTests(unittest.TestCase):
    def test_build_company_spec_normalizes_ids_and_media(self) -> None:
        req = SourceRequest(
            type="company",
            ids=["41077, 41077", " 287 ", "41077"],
            media="movies",
            fetch_count=24,
            score_mode="recency_bonus",
        )
        spec = build_source_spec(req)
        self.assertEqual(spec.type, "company")
        self.assertEqual(spec.ids, ("41077", "287"))
        self.assertEqual(spec.media, "movies")
        self.assertEqual(spec.fetch_count, 24)
        self.assertEqual(spec.score_mode, "recency_bonus")
        self.assertEqual(spec.target_ids(), ["41077-movies", "287-movies"])
        self.assertEqual(spec.token, spec.key()[:16])
        self.assertEqual(len(spec.token), 16)

        tv = build_source_spec(SourceRequest(type="production_company", ids=["41077"], media="tv"))
        self.assertEqual(tv.type, "company")
        self.assertEqual(tv.target_ids(), ["41077-tv"])
        self.assertNotEqual(tv.token, spec.token)
        self.assertNotEqual(
            spec.token,
            build_source_spec(SourceRequest(type="company", ids=["41077", "287"], media="movies", fetch_count=25, score_mode="recency_bonus")).token,
        )

    def test_build_source_spec_special_types(self) -> None:
        curated = build_source_spec(
            SourceRequest(type="curated", ids=["upcoming-movies"], media="tv", fetch_count=12, score_mode="recency_bonus")
        )
        self.assertEqual(curated.ids, ("upcoming-movies",))
        self.assertEqual(curated.media, "all")
        self.assertEqual(curated.target_ids(), ["upcoming-movies"])
        self.assertEqual(curated.score_mode, "recency_bonus")

        mdblist = build_source_spec(
            SourceRequest(
                type="mdblist",
                url="linaspurinis/new-movies",
                media="tv",
                fetch_count=10,
                score_mode="recency_bonus",
            )
        )
        self.assertEqual(mdblist.url, "linaspurinis/new-movies")
        self.assertEqual(mdblist.media, "all")
        self.assertEqual(mdblist.score_mode, "sqrt_age")
        self.assertEqual(mdblist.target_ids(), [])
        self.assertEqual(mdblist.canonical()["score_mode"], "")

    def test_collection_media_rules(self) -> None:
        tv = SourceRequest(type="collection", ids=["1241"], media="tv")
        with self.assertRaisesRegex(ValueError, "only contain films"):
            build_source_spec(tv)
        movies = build_source_spec(SourceRequest(type="collection", ids=["1241"], media="movies"))
        self.assertEqual(movies.media, "all")

        for id_type in ("network", "provider", "company", "genre", "keyword", "person"):
            spec = build_source_spec(SourceRequest(type=id_type, ids=["42"], media="tv"))
            self.assertEqual(spec.target_ids(), ["42-tv"])

    def test_build_source_spec_rejects_bad_input(self) -> None:
        bad_cases = [
            SourceRequest(type="person", ids=[]),
            SourceRequest(type="person", ids=["abc"]),
            SourceRequest(type="person", ids=["0"]),
            SourceRequest(type="person", ids=[", ".join(str(i) for i in range(1, 12))]),
            SourceRequest(type="curated", ids=["bogus"]),
            SourceRequest(type="curated", ids=["popular", "trending"]),
            SourceRequest(type="mdblist", url="https://example.com/not-a-list"),
        ]
        for req in bad_cases:
            with self.subTest(req=req):
                with self.assertRaises(ValueError):
                    build_source_spec(req)
        with self.assertRaisesRegex(ValueError, "Unknown source type"):
            build_source_spec(SourceRequest(type="movie", ids=["1"]))
        with self.assertRaisesRegex(ValueError, "not a TMDb ID"):
            build_source_spec(SourceRequest(type="keyword", ids=["superhero"]))

    def test_search_sources_skips_unsearchable_types(self) -> None:
        self.assertEqual(search_sources("network", "Netflix"), [])
        self.assertEqual(search_sources("mdblist", "anything"), [])
        self.assertEqual(search_sources("nope", "x"), [])
        self.assertEqual(search_sources("curated", "top")[0]["id"], "top_rated")
        with mock.patch("facet.studio.sources.search_entities", return_value=[{"id": "28"}]):
            self.assertEqual(search_sources("genre", "act", limit=3), [{"id": "28"}])
        with mock.patch("facet.studio.sources.search_entities", side_effect=AssertionError("not called")):
            self.assertEqual(search_sources("network", ""), [])

    def test_prepare_mdblist_strips_error_prefix(self) -> None:
        spec = build_source_spec(
            SourceRequest(type="mdblist", url="https://mdblist.com/lists/me/missing")
        )
        with mock.patch.dict(
            os.environ, {"TMDB_API_KEY": "key", "MDBLIST_API_KEY": "list-key"}, clear=False
        ), mock.patch(
            "facet.studio.sources.fetch_mdblist_items",
            side_effect=SystemExit("  ✗  List 'missing' not found."),
        ):
            with self.assertRaisesRegex(SourceError, r"^List 'missing' not found\.$"):
                prepare_source(spec)


class RecipeTests(unittest.TestCase):
    def test_save_list_overwrite_delete_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "recipes"
            base = load_preset("t2_flat").to_dict()
            base.update({"layout": "t1", "stagger_axis": "column", "tilt_deg": 12.5, "gap": 14})

            saved = save_recipe(directory, "  Neon   Drift  ", base)
            self.assertEqual(saved["id"], "neon-drift")
            self.assertEqual(saved["name"], "Neon Drift")
            self.assertFalse(saved["overwritten"])
            path = directory / "neon-drift.json"
            self.assertTrue(path.is_file())

            on_disk = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["name"], "Neon Drift")
            self.assertEqual(on_disk["layout"], "t1")
            self.assertEqual(on_disk["stagger_axis"], "column")
            self.assertEqual(on_disk["tilt_deg"], 12.5)
            self.assertEqual(load_preset(path).to_dict(), on_disk)

            listed = list_recipes(directory)
            self.assertEqual([(r["id"], r["name"]) for r in listed], [("neon-drift", "Neon Drift")])
            self.assertEqual(listed[0]["preset"]["gap"], 14)

            changed = {**base, "gap": 3}
            saved_again = save_recipe(directory, "Neon Drift", changed)
            self.assertTrue(saved_again["overwritten"])
            self.assertEqual(list_recipes(directory)[0]["preset"]["gap"], 3)

            self.assertTrue(delete_recipe(directory, "neon-drift"))
            self.assertFalse(delete_recipe(directory, "neon-drift"))
            self.assertEqual(list_recipes(directory), [])

    def test_recipe_ids_and_validation(self) -> None:
        self.assertEqual(recipe_id_for("A24 & Friends!"), "a24-friends")
        self.assertEqual(recipe_id_for("!!!"), "look")
        self.assertEqual(len(recipe_id_for("x" * 100)), 60)

        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            for bad_name in ("", "   ", "!!!", "x" * 61):
                with self.subTest(name=bad_name):
                    with self.assertRaises(ValueError):
                        save_recipe(directory, bad_name, load_preset("t2").to_dict())
            with self.assertRaises(ValueError):
                save_recipe(directory, "Bad preset", {"layout": "grid"})
            for bad_id in ("", "../escape", "a/b", "Bad_ID", "a" * 62):
                with self.subTest(recipe_id=bad_id):
                    with self.assertRaises(ValueError):
                        delete_recipe(directory, bad_id)

    def test_list_recipes_skips_unreadable_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            directory.mkdir(exist_ok=True)
            (directory / "broken.json").write_text("{not json", encoding="utf-8")
            (directory / "wrong.json").write_text('{"layout": "grid"}', encoding="utf-8")
            (directory / "Bad_Name.json").write_text(
                json.dumps(load_preset("t2").to_dict()), encoding="utf-8"
            )
            good = save_recipe(directory, "Good Look", load_preset("t2").to_dict())
            self.assertEqual([r["id"] for r in list_recipes(directory)], [good["id"]])

    def test_cli_parser_accepts_studio_and_new_render_types(self) -> None:
        parser = _build_parser()
        studio = parser.parse_args(
            ["studio", "--no-open", "--port", "8799", "--output-dir", "renders", "--recipes-dir", "looks"]
        )
        self.assertEqual(studio.func.__name__, "_cmd_studio")
        self.assertEqual(studio.host, "127.0.0.1")
        self.assertEqual(studio.port, 8799)
        self.assertTrue(studio.no_open)
        self.assertEqual(studio.output_dir, "renders")
        self.assertEqual(studio.recipes_dir, "looks")
        render = parser.parse_args(["render", "--id", "9715", "--type", "keyword"])
        self.assertEqual(render.id_type, "keyword")


def _make_prepared(
    spec: SourceSpec,
    *,
    name: str = "A24",
    slug: str = "company-41077-a24",
    with_portraits: bool = True,
) -> PreparedSource:
    colors = [(220, 60, 50, 255), (50, 180, 90, 255), (70, 110, 230, 255), (230, 190, 60, 255)]
    lands = [_solid_image(color) for color in colors]
    ports = [_solid_image(color, (200, 300)) for color in colors]
    return PreparedSource(
        spec=spec,
        token=spec.token,
        name=name,
        type=spec.type,
        type_label="Studio or company",
        ids=list(spec.ids),
        media=spec.media,
        fetch_count=spec.fetch_count,
        score_mode=spec.score_mode,
        slug=slug,
        titles=[
            {"name": "Title One", "year": "2024", "kind": "movie"},
            {"name": "Title Two", "year": "2023", "kind": "tv"},
        ],
        t1_landscapes=lands,
        t2_landscapes=[{"id": i + 1, "img": img} for i, img in enumerate(lands)],
        t2_portraits=[{"id": i + 1, "img": img} for i, img in enumerate(ports)] if with_portraits else [],
    )


def _preset_payload(name: str = "t2_flat") -> dict[str, object]:
    return load_preset(name).to_dict()


class StudioApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.recipes = self.root / "recipes"
        self.output = self.root / "renders"
        self.settings = self._make_settings()
        self.app = self._make_app(self.settings)
        self.client = self._make_client(self.app)
        self.client.__enter__()
        self.runtime = self.app.state.runtime

    def _make_settings(self, **overrides: object):
        from facet.studio.app import StudioSettings

        values = dict(
            recipes_dir=self.recipes,
            output_dir=self.output,
            preview_width=480,
            preview_height=270,
            preview_quality=85,
        )
        values.update(overrides)
        return StudioSettings(**values)

    def _make_app(self, settings):
        from facet.studio.app import create_app

        return create_app(settings)

    def _make_client(self, app):
        from fastapi.testclient import TestClient

        return TestClient(app)

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self._tmp.cleanup()

    def _source(self, **kwargs: object) -> PreparedSource:
        spec = build_source_spec(SourceRequest(type="company", ids=["41077"]))
        return _make_prepared(spec, **kwargs)

    def _wait_job(self, client, job_id: str, timeout: float = 25.0) -> dict[str, object]:
        deadline = time.time() + timeout
        last: dict[str, object] = {}
        while time.time() < deadline:
            res = client.get(f"/api/jobs/{job_id}")
            self.assertEqual(res.status_code, 200)
            last = res.json()
            if last["status"] in ("done", "error"):
                return last
            time.sleep(0.03)
        self.fail(f"Job {job_id} did not finish: {last}")

    def test_meta_and_assets_do_not_leak_secrets(self) -> None:
        sentinel = "SUPER_SECRET_SENTINEL_KEY_123"
        with mock.patch.dict(
            os.environ,
            {"TMDB_API_KEY": sentinel, "FANART_API_KEY": sentinel + "_F", "MDBLIST_API_KEY": sentinel + "_M"},
            clear=False,
        ):
            meta_res = self.client.get("/api/meta")
            self.assertEqual(meta_res.status_code, 200)
            self.assertNotIn(sentinel, meta_res.text)
            meta = meta_res.json()
            self.assertEqual(meta["keys"], {"tmdb": True, "fanart": True, "mdblist": True})
            self.assertEqual({row["id"] for row in meta["source_types"]}, {
                "network", "provider", "company", "person", "collection", "keyword", "genre", "curated", "mdblist"
            })
            self.assertEqual([look["id"] for look in meta["looks"]], ["t1", "t1_flat", "t2", "t2_flat"])
            self.assertEqual(len(meta["samples"]), 7)
            self.assertEqual([row["id"] for row in meta["curated_options"]], ["popular", "trending", "top_rated", "upcoming-movies"])
            self.assertEqual(meta["preview"], {"width": 480, "height": 270})
            self.assertEqual(meta["output_dir"], str(self.output.resolve()))
            self.assertEqual(meta["recipes_dir"], str(self.recipes.resolve()))
            self.assertEqual(meta["version"], "0.2.0")

            index = self.client.get("/")
            self.assertEqual(index.status_code, 200)
            self.assertIn("text/html", index.headers["content-type"])
            js = self.client.get("/assets/studio.js")
            self.assertEqual(js.status_code, 200)
            for body in (index.text, js.text, self.client.get("/assets/studio.css").text):
                self.assertNotIn(sentinel, body)

        with mock.patch.dict(os.environ, {"TMDB_API_KEY": "", "FANART_API_KEY": "", "MDBLIST_API_KEY": ""}, clear=False):
            self.assertEqual(self.client.get("/api/meta").json()["keys"], {"tmdb": False, "fanart": False, "mdblist": False})

    def test_search_endpoint(self) -> None:
        curated = self.client.get("/api/search", params={"type": "curated", "q": "top"})
        self.assertEqual(curated.status_code, 200)
        self.assertEqual(curated.json()["results"][0]["id"], "top_rated")

        with mock.patch.dict(os.environ, {"TMDB_API_KEY": ""}, clear=False):
            missing = self.client.get("/api/search", params={"type": "keyword", "q": "hero"})
            self.assertEqual(missing.status_code, 400)
            self.assertIn("TMDB_API_KEY", missing.json()["detail"])

        with mock.patch.dict(os.environ, {"TMDB_API_KEY": "key"}, clear=False), mock.patch(
            "facet.studio.app.search_sources", return_value=[{"id": "9715", "name": "superhero", "subtitle": "Keyword"}]
        ) as search:
            found = self.client.get("/api/search", params={"type": "keyword", "q": "super", "limit": 5})
            self.assertEqual(found.status_code, 200)
            self.assertEqual(found.json()["results"][0]["id"], "9715")
            search.assert_called_once_with("keyword", "super", 5)

        bad = self.client.get("/api/search", params={"type": "movie", "q": "x"})
        self.assertEqual(bad.status_code, 400)
        too_long = self.client.get("/api/search", params={"type": "genre", "q": "x" * 200})
        self.assertEqual(too_long.status_code, 422)

    def test_source_job_prepares_and_caches(self) -> None:
        spec = build_source_spec(SourceRequest(type="company", ids=["41077"]))
        calls: list[SourceSpec] = []

        def fake_prepare(spec_arg: SourceSpec, progress=None):
            calls.append(spec_arg)
            if progress:
                progress("Fetching titles", 0.4)
                progress("Loading artwork", 0.8)
            return _make_prepared(spec_arg)

        payload = {"type": "company", "ids": ["41077"], "media": "all", "fetch_count": 60, "score_mode": "sqrt_age"}
        with mock.patch("facet.studio.app.prepare_source", side_effect=fake_prepare):
            res = self.client.post("/api/source", json=payload)
            self.assertEqual(res.status_code, 200)
            job_id = res.json()["job_id"]
            job = self._wait_job(self.client, job_id)
            self.assertEqual(job["kind"], "source")
            self.assertEqual(job["status"], "done")
            self.assertEqual(job["progress"], 1.0)
            summary = job["result"]
            self.assertEqual(summary["token"], spec.token)
            self.assertEqual(summary["name"], "A24")
            self.assertEqual(summary["title_count"], 2)
            self.assertEqual(self.runtime.store.get(spec.token).slug, "company-41077-a24")

            again = self.client.post("/api/source", json=payload)
            self.assertEqual(again.status_code, 200)
            self.assertNotIn("job_id", again.json())
            self.assertEqual(again.json()["source"]["token"], spec.token)
        self.assertEqual(len(calls), 1)

        self.assertEqual(self.client.get("/api/jobs/doesnotexist").status_code, 404)

    def test_source_job_reports_errors(self) -> None:
        payload = {"type": "network", "ids": ["99999999"]}
        with mock.patch(
            "facet.studio.app.prepare_source", side_effect=SourceError("No titles with artwork came back.")
        ), mock.patch("facet.studio.jobs.traceback.print_exc"):
            res = self.client.post("/api/source", json=payload)
            self.assertEqual(res.status_code, 200)
            job = self._wait_job(self.client, res.json()["job_id"])
            self.assertEqual(job["status"], "error")
            self.assertEqual(job["message"], "No titles with artwork came back.")

    def test_source_request_validation(self) -> None:
        cases = [
            {"type": "company", "ids": ["abc"]},
            {"type": "company", "ids": []},
            {"type": "collection", "ids": ["1241"], "media": "tv"},
            {"type": "curated", "ids": ["nope"]},
            {"type": "mdblist", "url": "https://example.com/not-mdblist"},
            {"type": "movie", "ids": ["1"]},
            {"type": "company", "ids": ["1"], "fetch_count": 2},
            {"type": "company", "ids": ["1"], "bogus": True},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                res = self.client.post("/api/source", json=payload)
                self.assertIn(res.status_code, (400, 422))

    def test_preview_cache_seq_and_gradient(self) -> None:
        source = self._source()
        self.runtime.store.put(source)
        preset = _preset_payload("t2_flat")
        base = {"source_token": source.token, "preset": preset, "show_gradient": True}

        res = self.client.post("/api/preview", json={**base, "client_id": "a", "seq": 5})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["content-type"], "image/jpeg")
        self.assertEqual(res.headers["cache-control"], "no-store")
        self.assertNotEqual(res.headers["x-preview-ms"], "0")
        self.assertTrue(res.headers["x-preview-key"])
        image = Image.open(__import__("io").BytesIO(res.content))
        self.assertEqual(image.size, (480, 270))
        first = res.content

        cached = self.client.post("/api/preview", json={**base, "client_id": "a", "seq": 6})
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(cached.headers["x-preview-ms"], "0")
        self.assertEqual(cached.content, first)

        stale = self.client.post("/api/preview", json={**base, "client_id": "a", "seq": 4})
        self.assertEqual(stale.status_code, 409)
        newer = self.client.post("/api/preview", json={**base, "client_id": "a", "seq": 7})
        self.assertEqual(newer.status_code, 200)

        # Sequence numbers are tracked per browser client.
        other = self.client.post("/api/preview", json={**base, "client_id": "b", "seq": 1})
        self.assertEqual(other.status_code, 200)

        no_gradient = self.client.post(
            "/api/preview",
            json={**base, "client_id": "a", "seq": 8, "show_gradient": False},
        )
        self.assertEqual(no_gradient.status_code, 200)
        self.assertNotEqual(no_gradient.content, first)

        accent_preset = {**preset, "accent": [230, 20, 30]}
        red = self.client.post(
            "/api/preview",
            json={"source_token": source.token, "client_id": "a", "seq": 9, "preset": accent_preset, "show_gradient": True},
        )
        self.assertEqual(red.status_code, 200)
        self.assertNotEqual(red.content, first)

        expired = self.client.post(
            "/api/preview",
            json={"source_token": "deadbeefdeadbeef", "client_id": "a", "seq": 10, "preset": preset},
        )
        self.assertEqual(expired.status_code, 404)
        self.assertIn("expired", expired.json()["detail"].lower())

        invalid = self.client.post(
            "/api/preview",
            json={"source_token": source.token, "client_id": "a", "seq": 11, "preset": {**preset, "landscape_w": 9999}},
        )
        self.assertEqual(invalid.status_code, 422)

    def test_preview_t1_works(self) -> None:
        source = self._source()
        self.runtime.store.put(source)
        res = self.client.post(
            "/api/preview",
            json={"source_token": source.token, "seq": 1, "preset": _preset_payload("t1"), "show_gradient": True},
        )
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.content.startswith(b"\xff\xd8"))

    def _render(self, client, source: PreparedSource, preset: dict[str, object], resolution: str = "1080p") -> dict[str, object]:
        res = client.post(
            "/api/render",
            json={"source_token": source.token, "preset": preset, "show_gradient": True, "resolution": resolution},
        )
        self.assertEqual(res.status_code, 200)
        return self._wait_job(client, res.json()["job_id"], timeout=40.0)

    def test_render_jpg_and_png_files_and_download_headers(self) -> None:
        source = self._source()
        self.runtime.store.put(source)
        preset = {
            **_preset_payload("t2_flat"),
            "name": "My Look",
            "output_stem": "my-look",
            "image_ext": "jpg",
            "jpeg_quality": 88,
            "landscape_w": 300,
        }
        job = self._render(self.client, source, preset)
        self.assertEqual(job["kind"], "render")
        self.assertEqual(job["status"], "done", job.get("message"))
        result = job["result"]
        self.assertEqual(result["format"], "jpg")
        self.assertEqual(result["resolution"], "1080p")
        self.assertEqual((result["width"], result["height"]), (1920, 1080))
        self.assertEqual(result["file_name"], "my-look_1080p.jpg")
        self.assertEqual(result["relative_path"], "company-41077-a24/my-look_1080p.jpg")
        self.assertEqual(result["source_name"], "A24")
        self.assertEqual(result["preset_name"], "My Look")
        path = Path(result["path"])
        self.assertEqual(path, (self.output / "company-41077-a24" / "my-look_1080p.jpg").resolve())
        self.assertTrue(path.is_file())
        with Image.open(path) as rendered:
            self.assertEqual(rendered.size, (1920, 1080))
            self.assertEqual(rendered.format, "JPEG")
        self.assertEqual(result["bytes"], path.stat().st_size)

        file_res = self.client.get(f"/api/jobs/{job['id']}/file")
        self.assertEqual(file_res.status_code, 200)
        self.assertEqual(file_res.headers["content-type"], "image/jpeg")
        self.assertNotIn("content-disposition", file_res.headers)
        self.assertEqual(file_res.content, path.read_bytes())

        download = self.client.get(f"/api/jobs/{job['id']}/file", params={"download": "true"})
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download.headers["content-type"], "image/jpeg")
        self.assertEqual(download.headers["content-disposition"], 'attachment; filename="my-look_1080p.jpg"')
        self.assertEqual(download.content, path.read_bytes())

        # HEAD is not part of the route contract.
        self.assertEqual(self.client.head(f"/api/jobs/{job['id']}/file").status_code, 405)

        png_preset = {**preset, "output_stem": "still", "image_ext": "png"}
        png_job = self._render(self.client, source, png_preset)
        self.assertEqual(png_job["status"], "done", png_job.get("message"))
        png_result = png_job["result"]
        png_path = Path(png_result["path"])
        self.assertEqual(png_result["file_name"], "still_1080p.png")
        self.assertEqual(png_result["relative_path"], "company-41077-a24/still_1080p.png")
        shape = (png_result["width"], png_result["height"])
        self.assertEqual(shape, (1920, 1080))
        with Image.open(png_path) as rendered:
            self.assertEqual(rendered.format, "PNG")
            self.assertEqual(rendered.size, (1920, 1080))
        png_file = self.client.get(f"/api/jobs/{png_job['id']}/file", params={"download": "true"})
        self.assertEqual(png_file.status_code, 200)
        self.assertEqual(png_file.headers["content-type"], "image/png")
        self.assertEqual(png_file.headers["content-disposition"], 'attachment; filename="still_1080p.png"')

    def test_job_file_guards_against_paths_outside_output(self) -> None:
        source = self._source()
        self.runtime.store.put(source)
        preset = {**_preset_payload("t2_flat"), "output_stem": "guard"}
        job = self._render(self.client, source, preset)
        self.assertEqual(job["status"], "done", job.get("message"))
        internal = self.runtime.jobs._jobs[job["id"]]  # noqa: SLF001 - deliberate tamper test
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"not really an image")
        original = internal.result["path"]
        try:
            internal.result = {**internal.result, "path": str(outside)}
            blocked = self.client.get(f"/api/jobs/{job['id']}/file")
            self.assertEqual(blocked.status_code, 404)
            self.assertNotIn(b"not really an image", blocked.content)
        finally:
            internal.result["path"] = original

        self.assertEqual(self.client.get("/api/jobs/missing/file").status_code, 404)
        self.assertEqual(self.client.get(f"/api/jobs/{job['id']}/file").status_code, 200)

        # A source card cannot be rendered: non-render jobs do not expose files.
        self.assertEqual(self.client.get("/api/jobs/doesnotexist/file").status_code, 404)

    def test_render_refuses_source_slug_that_escapes_output(self) -> None:
        bad_source = self._source(slug="../escape")
        self.runtime.store.put(bad_source)
        preset = {**_preset_payload("t2_flat"), "output_stem": "nope"}
        with mock.patch("facet.studio.jobs.traceback.print_exc"):
            job = self._render(self.client, bad_source, preset)
        self.assertEqual(job["status"], "error")
        self.assertIn("escaped", job["message"])
        self.assertFalse((self.root / "escape").exists())
        self.assertFalse((self.output / "nope").exists())

    def test_render_requires_live_source(self) -> None:
        res = self.client.post(
            "/api/render",
            json={"source_token": "deadbeefdeadbeef", "preset": _preset_payload("t2"), "resolution": "1080p"},
        )
        self.assertEqual(res.status_code, 404)
        self.assertIn("expired", res.json()["detail"].lower())

    def test_recipe_api_roundtrip(self) -> None:
        preset = _preset_payload("t1_flat")
        saved = self.client.post("/api/recipes", json={"name": "  Neon   Drift ", "preset": preset})
        self.assertEqual(saved.status_code, 200)
        recipe = saved.json()["recipe"]
        self.assertEqual(recipe["id"], "neon-drift")
        self.assertEqual(recipe["name"], "Neon Drift")
        self.assertFalse(recipe["overwritten"])
        self.assertEqual([row["id"] for row in saved.json()["recipes"]], ["neon-drift"])
        path = self.recipes / "neon-drift.json"
        self.assertTrue(path.is_file())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["name"], "Neon Drift")
        self.assertEqual(load_preset(path).layout, "t1")

        updated = self.client.post(
            "/api/recipes", json={"name": "Neon Drift", "preset": {**preset, "gap": 16}}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json()["recipe"]["overwritten"])
        self.assertEqual(updated.json()["recipes"][0]["preset"]["gap"], 16)

        listed = self.client.get("/api/recipes")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([r["id"] for r in listed.json()["recipes"]], ["neon-drift"])

        self.assertEqual(self.client.post("/api/recipes", json={"name": "!!!", "preset": preset}).status_code, 400)
        self.assertEqual(self.client.post("/api/recipes", json={"name": "", "preset": preset}).status_code, 422)
        self.assertEqual(
            self.client.post("/api/recipes", json={"name": "Bad", "preset": {**preset, "layout": "grid"}}).status_code,
            422,
        )

        deleted = self.client.delete("/api/recipes/neon-drift")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["deleted"], "neon-drift")
        self.assertEqual(deleted.json()["recipes"], [])
        self.assertFalse(path.exists())
        self.assertEqual(self.client.delete("/api/recipes/neon-drift").status_code, 404)
        self.assertEqual(self.client.delete("/api/recipes/Bad_ID").status_code, 400)
        self.assertFalse(any(self.recipes.glob("*")))

    def test_recipes_endpoint_lists_existing_looks(self) -> None:
        preset = load_preset("t2").to_dict()
        save_recipe(self.recipes, "Alpha", preset)
        res = self.client.get("/api/recipes")
        self.assertEqual([r["id"] for r in res.json()["recipes"]], ["alpha"])


if __name__ == "__main__":
    unittest.main()
