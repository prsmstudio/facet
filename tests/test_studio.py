from __future__ import annotations

import base64
import io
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
from facet.sources.letterboxd import fetch_letterboxd_items, parse_item_name, parse_letterboxd_url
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
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            return {}

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("9715", "keyword", 4, verbose=False)

        self.assertEqual([item["id"] for _, item in rows], [2, 11, 5, 10])
        discover = [params for endpoint, params in calls if endpoint == "/discover/movie"]
        self.assertTrue(discover)
        self.assertTrue(all(p["with_keywords"] == "9715" and "without_keywords" in p for p in discover))
        without = set(str(discover[0]["without_keywords"]).split(","))
        self.assertTrue({"207767", "183728", "158713", "256466", "195669"}.issubset(without))
        tv_call = next(params for endpoint, params in calls if endpoint == "/discover/tv")
        self.assertEqual(tv_call["with_keywords"], "9715")
        self.assertIn("without_keywords", tv_call)

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            all_media = fetch_titles("287", "person", 8, verbose=False)
        self.assertEqual(
            [(kind, item["id"]) for kind, item in all_media],
            [("movie", 104), ("movie", 101), ("movie", 105), ("tv", 10)],
        )
        endpoints = {endpoint for endpoint, _ in calls}
        self.assertIn("/person/287/combined_credits", endpoints)
        self.assertTrue(all(e == "/person/287/combined_credits" or e.endswith("/keywords") for e in endpoints))
        self.assertIn("/movie/104/keywords", endpoints)
        self.assertIn("/tv/10/keywords", endpoints)

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            movies_only = fetch_titles("287-movies", "person", 4, verbose=False)
        self.assertEqual([kind for kind, _ in movies_only], ["movie", "movie", "movie"])
        self.assertEqual([item["id"] for _, item in movies_only], [104, 101, 105])
        endpoints = {endpoint for endpoint, _ in calls}
        self.assertIn("/person/287/combined_credits", endpoints)
        self.assertNotIn("/tv/10/keywords", endpoints)

        calls.clear()
        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            tv_only = fetch_titles("287-tv", "person", 4, verbose=False)
        self.assertEqual([(kind, item["id"]) for kind, item in tv_only], [("tv", 10)])
        endpoints = {endpoint for endpoint, _ in calls}
        self.assertIn("/person/287/combined_credits", endpoints)
        self.assertIn("/tv/10/keywords", endpoints)
        self.assertNotIn("/movie/101/keywords", endpoints)

    def test_director_uses_movie_credits_and_enforces_keywords(self) -> None:
        calls: list[str] = []
        crew = [
            {**_item(1, 10), "job": "Producer"},
            {**_item(2, 40), "job": "Director"},
            {**_item(3, 80), "job": "director"},
            {**_item(2, 40), "job": "Director"},
            {**_item(4, 100), "job": "Director", "adult": True},
            {**_item(5, 90, backdrop_path=None, poster_path=None), "job": "Director"},
            {**_item(6, 60), "job": "Director"},
            {**_item(7, 50), "job": "Writer"},
        ]

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            calls.append(endpoint)
            if endpoint == "/person/525/movie_credits":
                return {"crew": crew}
            if endpoint == "/movie/6/keywords":
                return {"keywords": [{"id": 207767, "name": "erotic thriller"}]}
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("525", "director", 8, verbose=False)
            self.assertEqual(
                [(kind, item["id"]) for kind, item in rows],
                [("movie", 3), ("movie", 2)],
            )
            self.assertEqual(rows[0][1]["media_type"], "movie")
            self.assertNotIn("/movie/4/keywords", calls)
            self.assertNotIn("/movie/1/keywords", calls)
            self.assertNotIn("/movie/7/keywords", calls)
            before = len(calls)
            self.assertEqual(fetch_titles("525-tv", "director", 8, verbose=False), [])
            self.assertEqual(len(calls), before)

    def test_letterboxd_parsing_and_list_resolution(self) -> None:
        self.assertEqual(
            parse_letterboxd_url("https://letterboxd.com/Alice/list/My-List/?page=2"),
            ("Alice", "My-List"),
        )
        self.assertEqual(parse_letterboxd_url("alice/list/my-list"), ("alice", "my-list"))
        with self.assertRaises(ValueError):
            parse_letterboxd_url("https://example.com/alice/list/my-list/")
        self.assertEqual(parse_item_name("Arrival (2016)"), ("Arrival", "2016"))
        self.assertEqual(parse_item_name("A &amp; B (2001)"), ("A & B", "2001"))
        self.assertEqual(parse_item_name("No Year"), ("No Year", ""))

        pages = {
            "https://letterboxd.com/alice/list/my-list/": (
                '<li class="posteritem numbered-list-item"><div data-item-name="Arrival (2016)" '
                'data-item-slug="arrival" data-item-link="/film/arrival/"></div></li>'
                '<li class="posteritem" data-item-name="The Godfather (1972)" data-item-slug="the-godfather"></li>'
                '<li class="posteritem"><div data-item-name="Blocked Film (2000)" data-item-slug="blocked-film"></div></li>'
                '<li class="posteritem"><div data-item-name="No Art (1999)" data-item-slug="no-art"></div></li>'
            ),
            "https://letterboxd.com/alice/list/my-list/page/2/": (
                '<li class="posteritem"><div data-item-name="Second Page Film (2020)" '
                'data-item-slug="second-page-film"></div></li>'
                '<li class="posteritem"><div data-item-name="Mystery Title" data-item-slug="mystery-title"></div></li>'
            ),
            "https://letterboxd.com/alice/list/my-list/page/3/": "<ul></ul>",
            "https://letterboxd.com/film/the-godfather/": (
                '<body data-tmdb-type="movie" data-tmdb-id="238">'
            ),
            "https://letterboxd.com/film/mystery-title/": (
                '<body data-tmdb-type="movie" data-tmdb-id="777">'
            ),
        }
        requested: list[str] = []

        class FakeResponse:
            def __init__(self, status_code: int, text: str) -> None:
                self.status_code = status_code
                self.text = text

        def fake_get(url: str, headers: dict[str, str] | None = None, timeout: int = 0) -> FakeResponse:
            if "/list/" in url:
                requested.append(url)
            if url in pages:
                return FakeResponse(200, pages[url])
            return FakeResponse(404, "")

        tmdb_calls: list[tuple[str, dict[str, object]]] = []

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            if verbose:
                raise AssertionError("Letterboxd resolution should stay quiet")
            params = dict(params or {})
            tmdb_calls.append((endpoint, params))
            if endpoint == "/search/movie":
                query = params.get("query")
                if query == "Arrival":
                    return {"results": [{**_item(329865, 80), "title": query, "release_date": "2016-11-10"}]}
                if query == "The Godfather":
                    return {"results": []}
                if query == "Blocked Film":
                    return {"results": [{**_item(900, 50), "title": query, "release_date": "2000-01-01"}]}
                if query == "No Art":
                    return {
                        "results": [
                            {
                                **_item(901, 20, backdrop_path=None, poster_path=None),
                                "title": query,
                                "release_date": "1999-01-01",
                            }
                        ]
                    }
                if query == "Second Page Film":
                    return {"results": [{**_item(902, 70), "title": query, "release_date": "2020-05-01"}]}
                return {"results": []}
            if endpoint == "/movie/238":
                return {**_item(238, 99), "release_date": "1972-03-14"}
            if endpoint == "/movie/777":
                return {**_item(777, 60), "release_date": "2015-01-01"}
            if endpoint == "/movie/900/keywords":
                return {"keywords": [{"id": 207767, "name": "erotic thriller"}]}
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.letterboxd.requests.get", side_effect=fake_get), mock.patch(
            "facet.sources.letterboxd._tmdb", side_effect=fake_tmdb
        ), mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            label, rows = fetch_letterboxd_items(
                "https://letterboxd.com/alice/list/my-list/", count=4, sort="ignored.desc"
            )

        self.assertEqual(label, "my_list")
        self.assertEqual(
            [(kind, item["id"]) for kind, item in rows],
            [("movie", 329865), ("movie", 238), ("movie", 902), ("movie", 777)],
        )
        # Every result carries a media_type for the renderer, including fallbacks.
        self.assertTrue(all(item["media_type"] == "movie" for _, item in rows))
        self.assertEqual(
            requested,
            [
                "https://letterboxd.com/alice/list/my-list/",
                "https://letterboxd.com/alice/list/my-list/page/2/",
                "https://letterboxd.com/alice/list/my-list/page/3/",
            ],
        )
        # The fallback film pages are fetched during resolution in parallel; sort is ignored.
        self.assertFalse(any("sort" in params for _, params in tmdb_calls))
        self.assertIn(("/movie/238", {"language": "en-US"}), tmdb_calls)
        # Keyword-blocked titles are resolved first, then dropped by their TMDb keywords.
        self.assertIn("/movie/900/keywords", [endpoint for endpoint, _ in tmdb_calls])
        self.assertNotIn(900, [item["id"] for _, item in rows])
        # Year-less entries never hit movie search; they resolve through the film page.
        search_queries = [params.get("query") for endpoint, params in tmdb_calls if endpoint == "/search/movie"]
        self.assertNotIn("Mystery Title", search_queries)

    def test_letterboxd_errors_are_clear_and_retry_403(self) -> None:
        class FakeResponse:
            def __init__(self, status_code: int, text: str = "") -> None:
                self.status_code = status_code
                self.text = text

        with mock.patch("facet.sources.letterboxd.requests.get", return_value=FakeResponse(404)):
            with self.assertRaisesRegex(SystemExit, "not found.*404"):
                fetch_letterboxd_items("https://letterboxd.com/alice/list/missing/", count=4)

        response = FakeResponse(403)
        with mock.patch(
            "facet.sources.letterboxd.requests.get", return_value=response
        ) as get, mock.patch("facet.sources.letterboxd.time.sleep"):
            with self.assertRaisesRegex(SystemExit, "403"):
                fetch_letterboxd_items("https://letterboxd.com/alice/list/private/", count=4)
        self.assertEqual(get.call_count, 2)

        with mock.patch(
            "facet.sources.letterboxd.requests.get",
            return_value=FakeResponse(200, "<title>Just a moment...</title>"),
        ), mock.patch("facet.sources.letterboxd.time.sleep"):
            with self.assertRaisesRegex(SystemExit, "browser challenge"):
                fetch_letterboxd_items("https://letterboxd.com/alice/list/busy/", count=4)

    def test_letterboxd_keeps_first_page_when_later_page_fails(self) -> None:
        class FakeResponse:
            def __init__(self, status_code: int, text: str = "") -> None:
                self.status_code = status_code
                self.text = text

        first = (
            '<li class="posteritem"><div data-item-name="Arrival (2016)" '
            'data-item-slug="arrival"></div></li>'
        )

        def fake_get(url: str, headers: dict[str, str] | None = None, timeout: int = 0) -> FakeResponse:
            if url.endswith("/my-list/"):
                return FakeResponse(200, first)
            return FakeResponse(403, "")

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            if endpoint == "/search/movie":
                return {
                    "results": [
                        {**_item(329865, 80), "title": "Arrival", "release_date": "2016-11-10"}
                    ]
                }
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            raise AssertionError(endpoint)

        with mock.patch("facet.sources.letterboxd.requests.get", side_effect=fake_get), mock.patch(
            "facet.sources.letterboxd.time.sleep"
        ), mock.patch("facet.sources.letterboxd._tmdb", side_effect=fake_tmdb), mock.patch(
            "facet.sources.tmdb._tmdb", side_effect=fake_tmdb
        ):
            # limit = count * 2 = 6, so the importer also requests page 2.
            label, rows = fetch_letterboxd_items(
                "https://letterboxd.com/alice/list/my-list/", count=3
            )
        self.assertEqual(label, "my_list")
        self.assertEqual([item["id"] for _, item in rows], [329865])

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
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("1241", "collection", 8, verbose=False)
            self.assertEqual(resolve_entity_name("1241", "collection"), "Harry Potter Collection")
            self.assertEqual(fetch_titles("1241-tv", "collection", 8, verbose=False), [])

        self.assertEqual([(kind, item["id"]) for kind, item in rows], [("movie", 2), ("movie", 1)])
        self.assertEqual(rows[0][1]["media_type"], "movie")
        # The -tv request must not even ask TMDb for the collection.
        self.assertEqual(sum(1 for endpoint, _ in collection_calls if endpoint == "/collection/1241"), 2)

    def test_non_discover_sources_fetch_and_enforce_item_keywords(self) -> None:
        parts = [
            {"id": 1, "title": "Normal Drama", "popularity": 90, "backdrop_path": "/a.jpg"},
            {"id": 2, "title": "Explicit Title", "popularity": 80, "backdrop_path": "/b.jpg"},
            {"id": 3, "title": "No Art", "popularity": 70},
        ]

        def fake_tmdb(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            self.assertFalse(verbose)
            if endpoint == "/collection/55":
                return {"parts": parts}
            if endpoint == "/movie/1/keywords":
                return {"keywords": [{"id": 9840, "name": "romance"}]}
            if endpoint == "/movie/2/keywords":
                return {"keywords": [{"id": 207767, "name": "erotic thriller"}]}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            rows = fetch_titles("55", "collection", 8, verbose=False)
        # Item 2 is rejected by its TMDb keyword; item 3 never needs a lookup.
        self.assertEqual([(kind, item["id"]) for kind, item in rows], [("movie", 1)])
        self.assertEqual(rows[0][1]["keywords"], [{"id": 9840, "name": "romance"}])

        # Curated chart candidates are enriched the same way.
        curated_calls: list[str] = []

        def fake_curated(endpoint: str, params: dict[str, object] | None = None, *, verbose: bool = True) -> dict[str, object]:
            curated_calls.append(endpoint)
            if endpoint == "/movie/popular":
                return {"results": [_item(10, 50), _item(11, 40)]}
            if endpoint == "/tv/popular":
                return {"results": [{**_item(12, 30), "name": "Show 12"}]}
            if endpoint == "/movie/10/keywords":
                return {"keywords": [{"id": 256466, "name": "erotic"}]}
            if endpoint == "/movie/11/keywords":
                return {"keywords": [{"id": 9840, "name": "romance"}]}
            if endpoint == "/tv/12/keywords":
                return {"keywords": []}
            raise AssertionError(f"Unexpected endpoint {endpoint}")

        with mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_curated):
            curated = fetch_titles("popular", "curated", 8, verbose=False)
        self.assertEqual([(kind, item["id"]) for kind, item in curated], [("movie", 11), ("tv", 12)])
        self.assertIn("/movie/10/keywords", curated_calls)
        self.assertIn("/tv/12/keywords", curated_calls)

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
                {"imdb_id": "tt6", "mediatype": "movie"},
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
            if endpoint == "/tv/102/keywords":
                return {"keywords": [{"id": 207767, "name": "erotic thriller"}]}
            if endpoint.endswith("/keywords"):
                return {"keywords": []}
            imdb_id = endpoint.rsplit("/", 1)[-1]
            table = {
                "tt1": ("movie", {"movie_results": [_item(101, 10)]}),
                "tt2": ("tv", {"tv_results": [{**_item(102, 60), "name": "Show 102"}]}),
                "tt3": ("movie", {"movie_results": [_item(103, 30, adult=True)]}),
                "tt4": ("movie", {"movie_results": [_item(104, 40, backdrop_path=None, poster_path=None)]}),
                "tt5": ("movie", {"movie_results": [_item(105, 50)]}),
                "tt6": ("movie", {"movie_results": [_item(106, 5)]}),
            }
            return table.get(imdb_id, (None, {}))[1]

        with mock.patch("facet.sources.mdblist.requests.get", side_effect=fake_get), mock.patch(
            "facet.sources.mdblist._tmdb", side_effect=fake_tmdb
        ), mock.patch("facet.sources.tmdb._tmdb", side_effect=fake_tmdb):
            label, rows = fetch_mdblist_items(
                "https://mdblist.com/lists/me/my-list", count=4, sort="imdbrating.desc"
            )

        self.assertEqual(label, "my_list")
        # 102 is rejected by its resolved TMDb keywords; 106 takes its slot.
        self.assertEqual([(kind, item["id"]) for kind, item in rows], [("movie", 101), ("movie", 105), ("movie", 106)])
        self.assertIn("/tv/102/keywords", tmdb_calls)
        self.assertIn("/movie/101/keywords", tmdb_calls)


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

        letterboxd = build_source_spec(
            SourceRequest(
                type="letterboxd",
                url="https://letterboxd.com/alice/list/the-awesome-sci-fi-list/",
                media="tv",
                fetch_count=10,
                score_mode="recency_bonus",
            )
        )
        self.assertEqual(letterboxd.url, "https://letterboxd.com/alice/list/the-awesome-sci-fi-list/")
        self.assertEqual(letterboxd.media, "all")
        self.assertEqual(letterboxd.score_mode, "sqrt_age")
        self.assertEqual(letterboxd.target_ids(), [])
        self.assertEqual(letterboxd.canonical()["score_mode"], "")

        director = build_source_spec(
            SourceRequest(type="director", ids=["525"], media="tv", score_mode="recency_bonus")
        )
        self.assertEqual(director.ids, ("525",))
        self.assertEqual(director.media, "all")
        self.assertEqual(director.target_ids(), ["525"])
        self.assertEqual(director.canonical()["score_mode"], "recency_bonus")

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
            SourceRequest(type="letterboxd", url="https://example.com/alice/list/my-list/"),
            SourceRequest(type="letterboxd", url=""),
            SourceRequest(type="director", ids=["abc"]),
            SourceRequest(type="director", ids=[]),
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
        self.assertEqual(search_sources("letterboxd", "anything"), [])
        self.assertEqual(search_sources("nope", "x"), [])
        self.assertEqual(search_sources("curated", "top")[0]["id"], "top_rated")
        with mock.patch("facet.studio.sources.search_entities", return_value=[{"id": "525"}]) as search:
            self.assertEqual(search_sources("director", "nolan", limit=4), [{"id": "525"}])
        search.assert_called_once_with("director", "nolan", limit=4)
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

    def test_prepare_letterboxd_needs_only_tmdb_and_strips_error_prefix(self) -> None:
        spec = build_source_spec(
            SourceRequest(type="letterboxd", url="https://letterboxd.com/alice/list/missing/")
        )
        with mock.patch.dict(os.environ, {"TMDB_API_KEY": "key"}, clear=True), mock.patch(
            "facet.studio.sources.fetch_letterboxd_items",
            side_effect=SystemExit("  ✗  List not found on Letterboxd (404)."),
        ) as fetch:
            with self.assertRaisesRegex(SourceError, r"^List not found on Letterboxd \(404\)\.$"):
                prepare_source(spec)
        fetch.assert_called_once_with("https://letterboxd.com/alice/list/missing/", 60)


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
        director = parser.parse_args(["render", "--id", "525", "--type", "director"])
        self.assertEqual(director.id_type, "director")
        letterboxd = parser.parse_args(
            ["render", "--url", "https://letterboxd.com/alice/list/my-list/", "--type", "letterboxd"]
        )
        self.assertEqual(letterboxd.url, "https://letterboxd.com/alice/list/my-list/")
        curated = parser.parse_args(["directors", "--name", "Wes Anderson", "--dry-run"])
        self.assertEqual(curated.func.__name__, "_cmd_directors")
        self.assertEqual(curated.name, ["Wes Anderson"])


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
                "network", "provider", "company", "person", "director", "collection", "keyword", "genre", "curated", "mdblist", "letterboxd"
            })
            self.assertEqual([look["id"] for look in meta["looks"]], ["t1", "t1_flat", "t2", "t2_flat"])
            self.assertEqual(len(meta["samples"]), 8)
            self.assertIn(
                {"type": "director", "ids": ["525"], "name": "Christopher Nolan", "note": "Director · 525"},
                meta["samples"],
            )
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
            letterboxd = self.client.get("/api/search", params={"type": "letterboxd", "q": "hero"})
            self.assertEqual(letterboxd.status_code, 200)
            self.assertEqual(letterboxd.json(), {"results": []})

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
            {"type": "letterboxd", "url": "https://letterboxd.com/alice/not-a-list/"},
            {"type": "director", "ids": ["abc"]},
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


def _card_logo_image(
    color: tuple[int, int, int, int] = (255, 255, 255, 255),
    size: tuple[int, int] = (160, 80),
) -> Image.Image:
    """A transparent logo with one opaque rectangle (so cropping is predictable)."""
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(img).rectangle((0, 0, size[0] - 1, size[1] - 1), fill=color)
    return img


class StudioCardApiTests(unittest.TestCase):
    NETFLIX_COLOR = "networks/213-netflix/logos/color/213_color_1.png"
    A24_COLOR = "companies/41077-a24/logos/color/41077_color_1.png"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.collections = self.root / "collections"
        self.recipes = self.root / "recipes"
        self.output = self.root / "renders"
        self._write_logo("networks/213-netflix/logos/color/213_color_1.png", (229, 9, 20, 255))
        self._write_logo("networks/213-netflix/logos/color/213_color_2.png", (229, 9, 20, 255))
        self._write_logo("networks/213-netflix/logos/color/213_color_10.png", (229, 9, 20, 255))
        self._write_logo("networks/213-netflix/logos/white/213_white_1.png", (255, 255, 255, 255))
        self._write_logo("networks/6-nbc/logos/color/6_color_1.png", (255, 255, 255, 255))
        self._write_logo("companies/41077-a24/logos/color/41077_color_1.png", (240, 235, 220, 255))
        # Files and folders the library must ignore.
        (self.collections / "networks" / "213-netflix" / "logos" / "color" / "notes.txt").write_text(
            "not a logo", encoding="utf-8"
        )
        (self.collections / "networks" / "999-empty" / "logos" / "color").mkdir(parents=True)
        (self.collections / "networks" / "999-empty" / "backdrops").mkdir(parents=True)

        from facet.studio.app import StudioSettings, create_app

        settings = StudioSettings(
            recipes_dir=self.recipes,
            output_dir=self.output,
            collections_dir=self.collections,
            preview_width=480,
            preview_height=270,
            preview_quality=85,
            card_preview_long_side=960,
        )
        self.app = create_app(settings)
        self.client = self._make_client(self.app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self._tmp.cleanup()

    def _write_logo(self, rel: str, color: tuple[int, int, int, int]) -> Path:
        path = self.collections / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        _card_logo_image(color).save(path, "PNG")
        return path

    def _make_client(self, app):
        from fastapi.testclient import TestClient

        return TestClient(app)

    def _wait_job(self, client, job_id: str, timeout: float = 40.0) -> dict[str, object]:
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

    def _upload(self, filename: str = "Brand Mark.png", image: Image.Image | None = None) -> dict[str, object]:
        image = image or _card_logo_image()
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        data = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        res = self.client.post("/api/cards/upload", json={"filename": filename, "data": data})
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()["logo"]

    def test_library_payload_and_logo_routes(self) -> None:
        from facet.cards import DEFAULT_CARD_LOOK, LEGACY_HOTFIXES
        from facet.studio.cards import CardLibrary

        res = self.client.get("/api/cards/library")
        self.assertEqual(res.status_code, 200)
        library = res.json()
        self.assertTrue(library["available"])
        self.assertEqual(library["collections_dir"], str(self.collections.resolve()))
        self.assertEqual([brand["name"] for brand in library["brands"]], ["NBC", "Netflix", "A24"])
        self.assertEqual(
            [brand["id"] for brand in library["brands"]],
            ["networks/6-nbc", "networks/213-netflix", "companies/41077-a24"],
        )
        nbc, netflix, a24 = library["brands"]
        self.assertEqual((nbc["tmdb_id"], nbc["category"], nbc["category_label"]), (6, "networks", "Networks"))
        self.assertEqual((netflix["name"], netflix["slug"], netflix["tmdb_id"]), ("Netflix", "213-netflix", 213))
        self.assertEqual(
            [logo["file"] for logo in netflix["logos"]],
            ["213_color_1.png", "213_color_2.png", "213_color_10.png", "213_white_1.png"],
        )
        self.assertEqual([logo["label"] for logo in netflix["logos"]], ["Color 1", "Color 2", "Color 10", "White 1"])
        self.assertEqual([logo["variant"] for logo in netflix["logos"]], ["color", "color", "color", "white"])
        self.assertEqual([logo["variant_label"] for logo in netflix["logos"]], ["Color", "Color", "Color", "White"])
        self.assertEqual(netflix["logos"][0]["ref"], self.NETFLIX_COLOR)
        self.assertEqual(netflix["logos"][0]["stem"], "213_color_1")
        self.assertIsNone(netflix["logos"][0]["hotfix"])
        self.assertEqual(nbc["logos"][0]["ref"], "networks/6-nbc/logos/color/6_color_1.png")
        self.assertEqual(nbc["logos"][0]["hotfix"], {"nudge_x": -15, "nudge_y": -12, "scale_mod": 1.0})
        self.assertEqual((a24["name"], a24["slug"]), ("A24", "41077-a24"))

        self.assertEqual(
            [preset["id"] for preset in library["presets"]],
            ["twilight", "charcoal", "smoke", "black", "paper", "transparent"],
        )
        self.assertEqual(library["default_look"], DEFAULT_CARD_LOOK)
        self.assertEqual(
            [(a["id"], a["ratio"], a["width"], a["height"]) for a in library["aspects"]],
            [("landscape", "16:9", 1920, 1080), ("square", "1:1", 1080, 1080), ("portrait", "9:16", 1080, 1920)],
        )
        self.assertEqual(library["hotfixes"], LEGACY_HOTFIXES)
        self.assertEqual(library["recipes"], [])
        self.assertEqual(library["preview_long_side"], 960)
        self.assertEqual(library["output_dir"], str(self.output.resolve()))
        self.assertEqual(library["recipes_dir"], str(self.recipes.resolve()))

        logo = self.client.get("/api/cards/logo/" + self.NETFLIX_COLOR)
        self.assertEqual(logo.status_code, 200)
        self.assertEqual(logo.headers["content-type"], "image/png")
        with Image.open(io.BytesIO(logo.content)) as img:
            self.assertEqual((img.format, img.size), ("PNG", (160, 80)))

        for bad in (
            "networks/213-netflix/logos/color/missing.png",
            "networks/213-netflix/logos/color/213_color_1.jpg",
            "networks/999-empty/logos/color/x.png",
            "networks/6-nbc/logos/color/../../../../secret.png",
        ):
            with self.subTest(bad=bad):
                self.assertNotEqual(self.client.get("/api/cards/logo/" + bad).status_code, 200)

        lib = CardLibrary(self.collections)
        self.assertIsNotNone(lib.resolve_ref(self.NETFLIX_COLOR))
        self.assertEqual(
            lib.brand_info(self.A24_COLOR),
            {"name": "A24", "slug": "companies-41077-a24", "category": "companies", "tmdb_id": 41077},
        )
        # A real PNG outside the collections root must never be resolved.
        _card_logo_image().save(self.root / "secret.png", "PNG")
        for bad_ref in (
            "networks/213-netflix/logos/color/../../../../secret.png",
            "networks/213-netflix/logos/color/..%2F..%2F..%2F..%2Fsecret.png",
            "../secret.png",
            "/networks/213-netflix/logos/color/213_color_1.png",
            "networks/213-netflix/color/213_color_1.png",
            "networks/213-netflix/logos/cover/213_color_1.png",
            "networks/.hidden/logos/color/213_color_1.png",
            "networks/213-netflix/logos/color/213_color_1.png\x00.png",
            "C:/secret.png",
        ):
            with self.subTest(bad_ref=bad_ref):
                self.assertIsNone(lib.resolve_ref(bad_ref))

    def test_upload_store_thumbnails_lru_and_validation(self) -> None:
        logo = self._upload("My Brand (1).png", _card_logo_image(size=(900, 400)))
        self.assertEqual(logo["name"], "My Brand (1).png")
        self.assertEqual(logo["stem"], "my-brand-1")
        self.assertEqual((logo["width"], logo["height"]), (900, 400))
        self.assertEqual(len(logo["token"]), 20)
        self.assertEqual(logo["url"], f"/api/cards/uploads/{logo['token']}")
        self.assertNotIn("image", logo)

        thumb = self.client.get(logo["url"])
        self.assertEqual(thumb.status_code, 200)
        self.assertEqual(thumb.headers["content-type"], "image/png")
        with Image.open(io.BytesIO(thumb.content)) as img:
            self.assertEqual((img.format, img.size, img.mode), ("PNG", (480, 213), "RGBA"))

        self.assertEqual(self.client.get("/api/cards/uploads/" + "0" * 20).status_code, 404)

        # JPEG uploads are accepted and keep their sanitised filename stem.
        jpg_buffer = io.BytesIO()
        _card_logo_image().convert("RGB").save(jpg_buffer, "JPEG")
        jpg_res = self.client.post(
            "/api/cards/upload",
            json={
                "filename": "photo.JPG",
                "data": "data:image/jpeg;base64," + base64.b64encode(jpg_buffer.getvalue()).decode("ascii"),
            },
        )
        self.assertEqual(jpg_res.status_code, 200, jpg_res.text)
        self.assertEqual((jpg_res.json()["logo"]["name"], jpg_res.json()["logo"]["stem"]), ("photo.JPG", "photo"))

        for payload, status in (
            ({"filename": "x.png", "data": "data:image/png;base64,!!!not-base64!!!"}, 400),
            ({"filename": "x.png", "data": "data:image/png;base64," + base64.b64encode(b"plain text").decode()}, 400),
            ({"filename": "x.png", "data": "data:image/png;base64,"}, 400),
            ({"filename": "x.png"}, 422),
            ({"data": "x", "extra": 1}, 422),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/cards/upload", json=payload).status_code, status)

        # Top the 12-item LRU up with 10 more uploads: nothing has been evicted yet.
        photo_token = jpg_res.json()["logo"]["token"]
        tokens = []
        for index in range(10):
            entry = self._upload(f"mark-{index}.png", _card_logo_image((index * 20 + 5, 40, 60, 255), size=(16, 16)))
            tokens.append(entry["token"])
        self.assertEqual(self.client.get(f"/api/cards/uploads/{photo_token}").status_code, 200)
        # Reading an upload promotes it to most-recently-used, so the next upload evicts the
        # oldest untouched entry (mark-0) instead of logo or photo.
        self.assertEqual(self.client.get(logo["url"]).status_code, 200)
        newest = self._upload("mark-last.png", _card_logo_image((200, 40, 60, 255), size=(16, 16)))
        self.assertEqual(self.client.get(f"/api/cards/uploads/{tokens[0]}").status_code, 404)
        self.assertEqual(self.client.get(f"/api/cards/uploads/{photo_token}").status_code, 200)
        self.assertEqual(self.client.get(logo["url"]).status_code, 200)
        self.assertEqual(self.client.get(newest["url"]).status_code, 200)

    def test_card_preview_jpeg_png_bounds_cache_and_sequence(self) -> None:
        def preview(ref: str = self.NETFLIX_COLOR, *, seq: int = 1, client_id: str = "tab-1", **extra: object):
            payload = {"logo_ref": ref, "look": extra.pop("look"), "client_id": client_id, "seq": seq, **extra}
            return self.client.post("/api/card/preview", json=payload)

        # Landscape opaque -> JPEG, 960x540, logo centred at 600x300.
        res = preview(look={"aspect": "landscape", "bg_type": "linear"}, seq=5)
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.headers["content-type"], "image/jpeg")
        bounds = json.loads(res.headers["x-card-bounds"])
        self.assertEqual(bounds["canvas"], {"width": 960, "height": 540})
        self.assertEqual(bounds["px"], {"x": 180, "y": 120, "w": 600, "h": 300})
        self.assertAlmostEqual(bounds["cx"], 0.5)
        self.assertAlmostEqual(bounds["cy"], 0.5)
        self.assertIn("x-card-key", res.headers)
        with Image.open(io.BytesIO(res.content)) as img:
            self.assertEqual((img.format, img.size, img.mode), ("JPEG", (960, 540), "RGB"))

        # Identical request served from the preview cache.
        cached = preview(look={"aspect": "landscape", "bg_type": "linear"}, seq=5)
        self.assertEqual(cached.status_code, 200)
        self.assertEqual(cached.headers["x-card-ms"], "0")
        self.assertEqual(cached.headers["x-card-key"], res.headers["x-card-key"])
        self.assertEqual(cached.content, res.content)

        # Out-of-order sequence numbers are rejected with an empty 409; a different tab is independent.
        stale = preview(look={"aspect": "landscape", "bg_type": "linear"}, seq=4)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.content, b"")
        self.assertEqual(preview(look={"aspect": "landscape", "bg_type": "linear"}, seq=6).status_code, 200)
        self.assertEqual(
            preview(look={"aspect": "landscape", "bg_type": "linear"}, seq=1, client_id="tab-2").status_code, 200
        )

        # Transparent portrait -> PNG with alpha; offsets/scaling move the logo box.
        clear = preview(
            look={
                "aspect": "portrait",
                "bg_type": "transparent",
                "scale": 0.5,
                "offset_x": 40,
                "offset_y": -30,
            },
            seq=1,
            client_id="clear",
        )
        self.assertEqual(clear.status_code, 200, clear.text)
        self.assertEqual(clear.headers["content-type"], "image/png")
        clear_bounds = json.loads(clear.headers["x-card-bounds"])
        self.assertEqual(clear_bounds["canvas"], {"width": 540, "height": 960})
        self.assertEqual(clear_bounds["px"], {"x": 215, "y": 427, "w": 150, "h": 75})
        with Image.open(io.BytesIO(clear.content)) as img:
            self.assertEqual((img.format, img.size, img.mode), ("PNG", (540, 960), "RGBA"))
            self.assertEqual(img.getpixel((0, 0))[3], 0)
            self.assertEqual(img.getpixel((215 + 75, 427 + 37))[:3], (229, 9, 20))
            self.assertEqual(img.getpixel((215 + 75, 427 + 37))[3], 255)

        # Square opaque preview and an upload token as the logo source.
        upload = self._upload("Brand Mark.png", _card_logo_image((10, 200, 30, 255)))
        square = self.client.post(
            "/api/card/preview",
            json={
                "logo_token": upload["token"],
                "look": {"aspect": "square", "bg_type": "solid", "solid_color": "#102030"},
                "client_id": "upload-tab",
                "seq": 1,
            },
        )
        self.assertEqual(square.status_code, 200, square.text)
        self.assertEqual(square.headers["content-type"], "image/jpeg")
        self.assertEqual(json.loads(square.headers["x-card-bounds"])["canvas"], {"width": 960, "height": 960})
        with Image.open(io.BytesIO(square.content)) as img:
            self.assertEqual((img.format, img.size), ("JPEG", (960, 960)))
            self.assertEqual(img.getpixel((0, 0)), (16, 32, 48))

        # Missing logos/tokens are 404 and do not consume a sequence number.
        missing = preview(ref="networks/213-netflix/logos/color/missing.png", look={"aspect": "square"}, seq=99, client_id="gaps")
        self.assertEqual(missing.status_code, 404)
        missing_token = self.client.post(
            "/api/card/preview",
            json={"logo_token": "0" * 20, "look": {"aspect": "square"}, "client_id": "gaps", "seq": 99},
        )
        self.assertEqual(missing_token.status_code, 404)
        traversal = preview(ref="../secret.png", look={"aspect": "square"}, seq=99, client_id="gaps")
        self.assertEqual(traversal.status_code, 404)
        self.assertEqual(preview(ref=self.NETFLIX_COLOR, look={"aspect": "square"}, seq=1, client_id="gaps").status_code, 200)

        # Invalid looks are 422 before the sequence is recorded.
        for bad_look in (
            {"aspect": "tall"},
            {"aspect": "landscape", "bg_type": "noise"},
            {"aspect": "landscape", "bg_type": "transparent", "format": "jpg"},
            {"aspect": "landscape", "solid_color": "#12345"},
            {"aspect": "landscape", "stem": "../escape.png"},
            {"aspect": "landscape", "unknown": True},
        ):
            with self.subTest(bad_look=bad_look):
                self.assertEqual(preview(look=bad_look, seq=99, client_id="invalid").status_code, 422)
        self.assertEqual(preview(look={"aspect": "landscape"}, seq=1, client_id="invalid").status_code, 200)

        for payload in (
            {"logo_ref": self.NETFLIX_COLOR, "logo_token": upload["token"], "look": {"aspect": "square"}},
            {"look": {"aspect": "square"}},
            {"logo_ref": self.NETFLIX_COLOR, "look": {"aspect": "square"}, "seq": -1},
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/card/preview", json=payload).status_code, 422)

    def test_card_render_jobs_paths_dims_and_file_route(self) -> None:
        upload = self._upload("Brand Mark.png", _card_logo_image())
        res = self.client.post(
            "/api/card/render",
            json={
                "logo_token": upload["token"],
                "look": {"aspect": "portrait", "bg_type": "transparent", "format": "png", "stem": "mark"},
                "resolution": "1080p",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        job = self._wait_job(self.client, res.json()["job_id"])
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(job["kind"], "card_render")
        result = job["result"]
        expected = self.output.resolve() / "cards" / "uploads" / "mark_1080p.png"
        self.assertEqual(result["path"], str(expected))
        self.assertEqual(result["relative_path"], "cards/uploads/mark_1080p.png")
        self.assertEqual(result["file_name"], "mark_1080p.png")
        self.assertEqual((result["format"], result["resolution"]), ("png", "1080p"))
        self.assertEqual((result["width"], result["height"]), (1080, 1920))
        self.assertEqual(result["bytes"], expected.stat().st_size)
        self.assertEqual((result["logo_name"], result["logo_slug"]), ("Brand Mark.png", "uploads"))
        self.assertEqual((result["aspect"], result["bg_spec"]), ("portrait", "transparent"))
        self.assertEqual(result["logo_bounds"]["canvas"], {"width": 1080, "height": 1920})
        with Image.open(expected) as img:
            self.assertEqual((img.format, img.mode, img.size), ("PNG", "RGBA", (1080, 1920)))
            self.assertEqual(img.getpixel((0, 0))[3], 0)
            self.assertEqual(img.getpixel((540, 960))[3], 255)

        inline = self.client.get(f"/api/jobs/{job['id']}/file")
        self.assertEqual(inline.status_code, 200)
        self.assertEqual(inline.headers["content-type"], "image/png")
        self.assertNotIn("attachment", inline.headers.get("content-disposition", ""))
        self.assertEqual(inline.content, expected.read_bytes())
        download = self.client.get(f"/api/jobs/{job['id']}/file", params={"download": "true"})
        self.assertEqual(download.status_code, 200)
        self.assertIn("attachment", download.headers["content-disposition"])
        self.assertIn("mark_1080p.png", download.headers["content-disposition"])
        self.assertEqual(self.client.get("/api/jobs/missing/file").status_code, 404)

        # 4K JPEG from a library brand with a custom stem and free placement.
        look = {
            "aspect": "landscape",
            "bg_type": "linear",
            "linear_from": "#101820",
            "linear_to": "#405060",
            "linear_angle": 90,
            "format": "jpg",
            "jpeg_quality": 88,
            "stem": "a24_still",
            "offset_x": 120,
            "offset_y": -45,
            "scale": 1.1,
        }
        res2 = self.client.post(
            "/api/card/render",
            json={"logo_ref": self.A24_COLOR, "look": look, "resolution": "4k"},
        )
        self.assertEqual(res2.status_code, 200, res2.text)
        job2 = self._wait_job(self.client, res2.json()["job_id"], timeout=60.0)
        self.assertEqual(job2["status"], "done", job2)
        result2 = job2["result"]
        expected2 = self.output.resolve() / "cards" / "companies-41077-a24" / "a24_still_4k.jpg"
        self.assertEqual(result2["path"], str(expected2))
        self.assertEqual(result2["relative_path"], "cards/companies-41077-a24/a24_still_4k.jpg")
        self.assertEqual((result2["logo_name"], result2["logo_slug"]), ("A24", "companies-41077-a24"))
        self.assertEqual((result2["format"], result2["resolution"]), ("jpg", "4k"))
        self.assertEqual((result2["width"], result2["height"]), (3840, 2160))
        self.assertEqual(result2["bytes"], expected2.stat().st_size)
        self.assertEqual(result2["bg_spec"], "linear:101820:405060:90")
        self.assertEqual(result2["logo_bounds"]["canvas"], {"width": 3840, "height": 2160})
        self.assertGreater(result2["logo_bounds"]["px"]["x"], 1920 - result2["logo_bounds"]["px"]["w"] // 2)
        with Image.open(expected2) as img:
            self.assertEqual((img.format, img.mode, img.size), ("JPEG", "RGB", (3840, 2160)))
        inline2 = self.client.get(f"/api/jobs/{job2['id']}/file")
        self.assertEqual(inline2.status_code, 200)
        self.assertEqual(inline2.headers["content-type"], "image/jpeg")

        # Invalid render requests never queue a job or write outside the output folder.
        before = sorted(p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file())
        for payload, status in (
            ({"logo_ref": self.A24_COLOR, "look": {"bg_type": "transparent", "format": "jpg"}}, 422),
            ({"logo_ref": self.A24_COLOR, "look": {"aspect": "square", "stem": "../escape"}}, 422),
            ({"logo_ref": self.A24_COLOR, "look": {"aspect": "square"}, "resolution": "8k"}, 422),
            ({"logo_ref": self.A24_COLOR, "logo_token": upload["token"], "look": {"aspect": "square"}}, 422),
            ({"look": {"aspect": "square"}}, 422),
            ({"logo_ref": "networks/213-netflix/logos/color/missing.png", "look": {"aspect": "square"}}, 404),
            ({"logo_token": "0" * 20, "look": {"aspect": "square"}}, 404),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/card/render", json=payload).status_code, status)
        after = sorted(p.relative_to(self.output).as_posix() for p in self.output.rglob("*") if p.is_file())
        self.assertEqual(before, after)
        self.assertFalse((self.root / "escape_1080p.png").exists())

    def test_card_recipe_api_roundtrip_and_validation(self) -> None:
        look = {
            "aspect": "portrait",
            "bg_type": "solid",
            "solid_color": "#ABCdef",
            "format": "jpg",
            "jpeg_quality": 90,
            "stem": "portrait_mark",
            "offset_x": 40,
            "offset_y": -25,
            "scale": 1.2,
        }
        saved = self.client.post("/api/card-recipes", json={"name": "  Portrait   Smoke ", "look": look})
        self.assertEqual(saved.status_code, 200, saved.text)
        body = saved.json()
        recipe = body["recipe"]
        self.assertEqual(recipe["id"], "portrait-smoke")
        self.assertEqual(recipe["name"], "Portrait Smoke")
        self.assertFalse(recipe["overwritten"])
        self.assertEqual(recipe["bg_spec"], "abcdef")
        self.assertEqual(recipe["look"]["solid_color"], "#abcdef")
        self.assertEqual(recipe["look"]["aspect"], "portrait")
        self.assertEqual([row["id"] for row in body["recipes"]], ["portrait-smoke"])
        path = self.recipes / "cards" / "portrait-smoke.json"
        self.assertTrue(path.is_file())
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["name"], "Portrait Smoke")
        self.assertEqual(stored["look"]["bg_type"], "solid")
        self.assertEqual(stored["look"]["solid_color"], "#abcdef")
        library = self.client.get("/api/cards/library").json()
        self.assertEqual([row["id"] for row in library["recipes"]], ["portrait-smoke"])
        self.assertEqual(library["recipes"][0]["bg_spec"], "abcdef")

        updated = self.client.post(
            "/api/card-recipes", json={"name": "Portrait Smoke", "look": {**look, "offset_x": -60}}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertTrue(updated.json()["recipe"]["overwritten"])
        self.assertEqual(updated.json()["recipe"]["look"]["offset_x"], -60)
        listed = self.client.get("/api/card-recipes")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([row["id"] for row in listed.json()["recipes"]], ["portrait-smoke"])
        self.assertEqual(listed.json()["recipes"][0]["bg_spec"], "abcdef")

        for payload, status in (
            ({"name": "!!!", "look": look}, 400),
            ({"name": "   ", "look": look}, 422),
            ({"name": "x" * 61, "look": look}, 422),
            ({"name": "ok", "look": {**look, "aspect": "tall"}}, 422),
            ({"name": "ok", "look": {"bg_type": "transparent", "format": "jpg"}}, 422),
            ({"name": "ok", "look": {**look, "solid_color": "nope"}}, 422),
            ({"name": "ok", "look": {**look, "stem": "../escape"}}, 422),
            ({"name": "ok", "look": {**look, "unknown": True}}, 422),
        ):
            with self.subTest(payload=payload):
                self.assertEqual(self.client.post("/api/card-recipes", json=payload).status_code, status)
        self.assertEqual([p.name for p in (self.recipes / "cards").iterdir()], ["portrait-smoke.json"])

        deleted = self.client.delete("/api/card-recipes/portrait-smoke")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(deleted.json()["deleted"], "portrait-smoke")
        self.assertEqual(deleted.json()["recipes"], [])
        self.assertFalse(path.exists())
        self.assertEqual(self.client.delete("/api/card-recipes/portrait-smoke").status_code, 404)
        self.assertEqual(self.client.delete("/api/card-recipes/Bad_ID").status_code, 400)
        self.assertEqual(self.client.delete("/api/card-recipes/.hidden").status_code, 400)


if __name__ == "__main__":
    unittest.main()
