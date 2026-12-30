"""Local Facet Studio server (FastAPI + uvicorn).

The browser only talks to this local process; TMDb / Fanart / MDBList keys are
read from the environment here and never sent to the client. Letterboxd list
imports need only TMDb because they read public list pages.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from .. import __version__
from ..cards import (
    ASPECT_ORDER,
    CARD_ASPECTS,
    CARD_PRESETS,
    DEFAULT_CARD_LOOK,
    LEGACY_HOTFIXES,
    card_logo_bounds,
    preview_resolution,
    render_card,
    save_card,
)
from ..config import RESOLUTIONS, load_preset
from ..paths import default_collections_dir
from ..paths import recipes_dir as default_recipes_dir
from ..paths import studio_output_dir as default_output_dir
from ..pipeline import compose_image
from ..render import save_image
from ..sources.tmdb import CURATED_OPTIONS
from .cards import CardLibrary, LogoStore, decode_upload_data
from .jobs import JobManager
from .models import (
    CardPreviewRequest,
    CardRecipeRequest,
    CardRenderRequest,
    CardUploadRequest,
    PreviewRequest,
    RecipeRequest,
    RenderRequest,
    SourceRequest,
)
from .recipes import (
    delete_card_recipe,
    delete_recipe,
    list_card_recipes,
    list_recipes,
    save_card_recipe,
    save_recipe,
)
from .sources import (
    SAMPLE_SOURCES,
    SOURCE_TYPES,
    PreparedSource,
    build_source_spec,
    prepare_source,
    search_sources,
)

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

BUILTIN_LOOKS: list[dict[str, str]] = [
    {
        "id": "t1",
        "label": "Wide grid · angled",
        "short": "Wide / angled",
        "note": "Uniform landscape rows caught in perspective.",
    },
    {
        "id": "t1_flat",
        "label": "Wide grid · flat tilt",
        "short": "Wide / flat tilt",
        "note": "Uniform landscape rows with the classic -10° tilt and pan, no perspective warp.",
    },
    {
        "id": "t2",
        "label": "Mixed columns · angled",
        "short": "Mixed / angled",
        "note": "Poster and landscape cards in a tilted perspective.",
    },
    {
        "id": "t2_flat",
        "label": "Mixed columns · flat tilt",
        "short": "Mixed / flat tilt",
        "note": "Mixed card rhythm with the classic -10° tilt and pan, no perspective warp.",
    },
]


@dataclass
class StudioSettings:
    recipes_dir: Path = field(default_factory=default_recipes_dir)
    output_dir: Path = field(default_factory=default_output_dir)
    collections_dir: Path = field(default_factory=default_collections_dir)
    preview_width: int = 1280
    preview_height: int = 720
    preview_quality: int = 88
    card_preview_long_side: int = 960

    @property
    def preview_scale(self) -> float:
        return self.preview_width / 1920.0


class SourceStore:
    """In-memory LRU of prepared sources (artwork included) keyed by token."""

    def __init__(self, max_items: int = 2) -> None:
        self._lock = threading.Lock()
        self._items: OrderedDict[str, PreparedSource] = OrderedDict()
        self._max = max_items

    def get(self, token: str) -> PreparedSource | None:
        with self._lock:
            source = self._items.get(token)
            if source:
                self._items.move_to_end(token)
            return source

    def put(self, source: PreparedSource) -> None:
        with self._lock:
            self._items[source.token] = source
            self._items.move_to_end(source.token)
            while len(self._items) > self._max:
                self._items.popitem(last=False)


class PreviewCache:
    def __init__(self, max_items: int = 24) -> None:
        self._lock = threading.Lock()
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._max = max_items

    def get(self, key: str) -> bytes | None:
        with self._lock:
            data = self._items.get(key)
            if data is not None:
                self._items.move_to_end(key)
            return data

    def put(self, key: str, data: bytes) -> None:
        with self._lock:
            self._items[key] = data
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


class StudioRuntime:
    def __init__(self, settings: StudioSettings) -> None:
        self.settings = settings
        self.store = SourceStore(max_items=2)
        self.jobs = JobManager(max_workers=2)
        self.preview_cache = PreviewCache(max_items=24)
        self.preview_render_lock = threading.Lock()
        self.seq_lock = threading.Lock()
        self.latest_seq: OrderedDict[str, int] = OrderedDict()
        self.card_library = CardLibrary(settings.collections_dir)
        self.logo_store = LogoStore(max_items=12)
        self.card_preview_cache = PreviewCache(max_items=32)
        self.card_render_lock = threading.Lock()


def _card_library_payload(runtime: StudioRuntime, settings: StudioSettings) -> dict[str, Any]:
    brands = runtime.card_library.brands()
    aspects = [
        {
            "id": aspect_id,
            "label": CARD_ASPECTS[aspect_id]["label"],
            "ratio": CARD_ASPECTS[aspect_id]["ratio"],
            "width": CARD_ASPECTS[aspect_id]["width"],
            "height": CARD_ASPECTS[aspect_id]["height"],
        }
        for aspect_id in ASPECT_ORDER
    ]
    return {
        "available": bool(brands),
        "collections_dir": str(runtime.card_library.library_root()),
        "brands": brands,
        "presets": CARD_PRESETS,
        "default_look": DEFAULT_CARD_LOOK,
        "aspects": aspects,
        "hotfixes": LEGACY_HOTFIXES,
        "recipes": list_card_recipes(settings.recipes_dir),
        "preview_long_side": settings.card_preview_long_side,
        "output_dir": str(settings.output_dir.resolve()),
        "recipes_dir": str(settings.recipes_dir.resolve()),
    }


def _resolve_card_logo(
    runtime: StudioRuntime, logo_ref: str | None, logo_token: str | None
) -> tuple[Any, dict[str, Any]]:
    if logo_ref:
        ref = logo_ref.strip()
        image = runtime.card_library.load_logo(ref)
        if image is None:
            raise HTTPException(status_code=404, detail="Logo not found in the local library.")
        info = runtime.card_library.brand_info(ref)
        return image, {
            "key": "ref:" + ref,
            "name": info["name"],
            "slug": info["slug"],
            "stem": Path(ref).stem,
        }
    token = (logo_token or "").strip()
    entry = runtime.logo_store.get(token)
    if entry is None:
        raise HTTPException(status_code=404, detail="Uploaded logo expired - upload it again.")
    return entry["image"], {
        "key": "upload:" + token,
        "name": entry["name"],
        "slug": "uploads",
        "stem": entry["stem"],
    }


def _meta_payload(runtime: StudioRuntime) -> dict[str, Any]:
    looks: list[dict[str, Any]] = []
    for row in BUILTIN_LOOKS:
        try:
            preset = load_preset(row["id"])
        except (FileNotFoundError, ValueError):
            continue
        looks.append(
            {
                "id": row["id"],
                "label": row["label"],
                "short": row["short"],
                "note": row["note"],
                "preset": preset.to_dict(),
            }
        )
    settings = runtime.settings
    return {
        "version": __version__,
        "keys": {
            "tmdb": bool(os.getenv("TMDB_API_KEY")),
            "fanart": bool(os.getenv("FANART_API_KEY")),
            "mdblist": bool(os.getenv("MDBLIST_API_KEY")),
        },
        "source_types": SOURCE_TYPES,
        "curated_options": CURATED_OPTIONS,
        "samples": SAMPLE_SOURCES,
        "looks": looks,
        "recipes": list_recipes(settings.recipes_dir),
        "preview": {"width": settings.preview_width, "height": settings.preview_height},
        "output_dir": str(settings.output_dir.resolve()),
        "recipes_dir": str(settings.recipes_dir.resolve()),
    }


def _source_work(runtime: StudioRuntime, spec: Any):  # type: ignore[no-untyped-def]
    def work(progress):  # type: ignore[no-untyped-def]
        source = prepare_source(spec, progress)
        runtime.store.put(source)
        return source.summary()

    return work


def create_app(settings: StudioSettings | None = None) -> FastAPI:
    settings = settings or StudioSettings()
    runtime = StudioRuntime(settings)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            runtime.jobs.shutdown()

    app = FastAPI(
        title="Facet Studio",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.runtime = runtime

    @app.get("/api/meta")
    def get_meta() -> dict[str, Any]:
        return _meta_payload(runtime)

    @app.get("/api/recipes")
    def get_recipes() -> dict[str, Any]:
        return {"recipes": list_recipes(settings.recipes_dir)}

    @app.post("/api/recipes")
    def post_recipe(req: RecipeRequest) -> dict[str, Any]:
        try:
            recipe = save_recipe(settings.recipes_dir, req.name, req.preset.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"recipe": recipe, "recipes": list_recipes(settings.recipes_dir)}

    @app.delete("/api/recipes/{recipe_id}")
    def remove_recipe(recipe_id: str) -> dict[str, Any]:
        try:
            removed = delete_recipe(settings.recipes_dir, recipe_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Look not found")
        return {"deleted": recipe_id, "recipes": list_recipes(settings.recipes_dir)}

    @app.get("/api/search")
    def search(
        type: str = Query(..., max_length=24),
        q: str = Query(default="", max_length=120),
        limit: int = Query(default=8, ge=1, le=12),
    ) -> dict[str, Any]:
        id_type = type.strip().lower()
        if id_type == "curated":
            return {"results": search_sources(id_type, q, limit)}
        if id_type not in {row["id"] for row in SOURCE_TYPES}:
            raise HTTPException(status_code=400, detail="Unknown source type")
        if id_type not in ("mdblist", "letterboxd") and not os.getenv("TMDB_API_KEY"):
            raise HTTPException(status_code=400, detail="TMDB_API_KEY is missing from .env")
        return {"results": search_sources(id_type, q, limit)}

    @app.post("/api/source")
    def post_source(req: SourceRequest) -> dict[str, Any]:
        try:
            spec = build_source_spec(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        existing = runtime.store.get(spec.token)
        if existing is not None:
            return {"source": existing.summary()}
        job_id = runtime.jobs.submit("source", _source_work(runtime, spec))
        return {"job_id": job_id}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = runtime.jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Job not found")
        return job

    @app.post("/api/preview")
    def preview(req: PreviewRequest) -> Response:
        source = runtime.store.get(req.source_token)
        if source is None:
            raise HTTPException(
                status_code=404,
                detail="Source expired — reload the artwork for this selection.",
            )
        try:
            preset = req.preset.to_preset()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Drop superseded drafts before queueing for the renderer.
        with runtime.seq_lock:
            latest = runtime.latest_seq.get(req.client_id)
            if latest is not None and req.seq < latest:
                return Response(status_code=409)
            if latest is None or req.seq > latest:
                runtime.latest_seq[req.client_id] = req.seq
                runtime.latest_seq.move_to_end(req.client_id)
                while len(runtime.latest_seq) > 64:
                    runtime.latest_seq.popitem(last=False)

        cache_key = hashlib.sha1(
            (
                req.source_token
                + "|"
                + req.preset.model_dump_json()
                + f"|{req.show_gradient}"
            ).encode("utf-8")
        ).hexdigest()

        cached = runtime.preview_cache.get(cache_key)
        if cached is not None:
            return Response(
                content=cached,
                media_type="image/jpeg",
                headers={"Cache-Control": "no-store", "X-Preview-Ms": "0", "X-Preview-Key": cache_key},
            )

        with runtime.preview_render_lock:
            with runtime.seq_lock:
                current = runtime.latest_seq.get(req.client_id)
                if current is not None and req.seq < current:
                    return Response(status_code=409)
            cached = runtime.preview_cache.get(cache_key)
            if cached is not None:
                return Response(
                    content=cached,
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-store", "X-Preview-Ms": "0", "X-Preview-Key": cache_key},
                )
            started = time.perf_counter()
            try:
                image = compose_image(
                    source.landscapes_for(preset.layout),
                    source.portraits_for(preset.layout),
                    preset,
                    settings.preview_width,
                    settings.preview_height,
                    settings.preview_scale,
                    show_gradient=req.show_gradient,
                )
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Preview failed: {exc}") from exc
            rgb = image.convert("RGB")
            buffer = io.BytesIO()
            rgb.save(buffer, "JPEG", quality=settings.preview_quality, optimize=False)
            data = buffer.getvalue()
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            runtime.preview_cache.put(cache_key, data)

        return Response(
            content=data,
            media_type="image/jpeg",
            headers={
                "Cache-Control": "no-store",
                "X-Preview-Ms": str(elapsed_ms),
                "X-Preview-Key": cache_key,
            },
        )

    @app.post("/api/render")
    def render(req: RenderRequest) -> dict[str, Any]:
        source = runtime.store.get(req.source_token)
        if source is None:
            raise HTTPException(
                status_code=404,
                detail="Source expired — reload the artwork for this selection.",
            )
        try:
            preset = req.preset.to_preset()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        width, height, scale = RESOLUTIONS[req.resolution]
        ext = preset.image_ext
        resolved_output_root = settings.output_dir.resolve()

        def work(progress):  # type: ignore[no-untyped-def]
            progress(f"Composing {req.resolution}", 0.15)
            image = compose_image(
                source.landscapes_for(preset.layout),
                source.portraits_for(preset.layout),
                preset,
                width,
                height,
                scale,
                show_gradient=req.show_gradient,
            )
            progress("Writing image file", 0.78)
            out_dir = (settings.output_dir / source.slug).resolve()
            try:
                out_dir.relative_to(resolved_output_root)
            except ValueError as exc:
                raise RuntimeError("Output directory escaped the Studio output folder") from exc
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"{preset.output_stem}_{req.resolution}.{ext}"
            saved = save_image(image, path, quality=preset.jpeg_quality)
            saved_resolved = saved.resolve()
            try:
                rel = saved_resolved.relative_to(resolved_output_root).as_posix()
            except ValueError as exc:
                raise RuntimeError("Rendered file escaped the output directory") from exc
            return {
                "path": str(saved_resolved),
                "relative_path": rel,
                "file_name": saved_resolved.name,
                "format": ext,
                "resolution": req.resolution,
                "width": width,
                "height": height,
                "bytes": saved_resolved.stat().st_size,
                "source_name": source.name,
                "source_slug": source.slug,
                "preset_name": preset.name,
            }

        job_id = runtime.jobs.submit("render", work)
        return {"job_id": job_id}

    # ------------------------------------------------------------------
    # Logo cards
    # ------------------------------------------------------------------

    @app.get("/api/cards/library")
    def get_card_library() -> dict[str, Any]:
        return _card_library_payload(runtime, settings)

    @app.get("/api/cards/logo/{ref:path}")
    def get_card_logo(ref: str) -> FileResponse:
        path = runtime.card_library.resolve_ref(ref)
        if path is None:
            raise HTTPException(status_code=404, detail="Logo not found in the local library.")
        return FileResponse(
            path,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/cards/upload")
    def post_card_upload(req: CardUploadRequest) -> dict[str, Any]:
        try:
            data = decode_upload_data(req.data)
            entry = runtime.logo_store.put(req.filename, data)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"logo": {**entry, "url": f"/api/cards/uploads/{entry['token']}"}}

    @app.get("/api/cards/uploads/{token}")
    def get_card_upload(token: str) -> Response:
        entry = runtime.logo_store.get(token)
        if entry is None:
            raise HTTPException(status_code=404, detail="Uploaded logo expired - upload it again.")
        thumb = entry["image"].copy()
        thumb.thumbnail((480, 480), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        thumb.save(buffer, "PNG")
        return Response(
            content=buffer.getvalue(),
            media_type="image/png",
            headers={"Cache-Control": "private, max-age=3600"},
        )

    def _check_card_seq(req: CardPreviewRequest) -> Response | None:
        with runtime.seq_lock:
            latest = runtime.latest_seq.get(req.client_id)
            if latest is not None and req.seq < latest:
                return Response(status_code=409)
            if latest is None or req.seq > latest:
                runtime.latest_seq[req.client_id] = req.seq
                runtime.latest_seq.move_to_end(req.client_id)
                while len(runtime.latest_seq) > 96:
                    runtime.latest_seq.popitem(last=False)
        return None

    @app.post("/api/card/preview")
    def card_preview(req: CardPreviewRequest) -> Response:
        logo_image, logo_info = _resolve_card_logo(runtime, req.logo_ref, req.logo_token)
        try:
            look = req.look.to_look()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        stale = _check_card_seq(req)
        if stale is not None:
            return stale

        cache_key = hashlib.sha1(
            (logo_info["key"] + "|" + req.look.model_dump_json() + f"|{settings.card_preview_long_side}").encode(
                "utf-8"
            )
        ).hexdigest()
        bounds = card_logo_bounds(
            logo_image, look, preview_resolution(look, settings.card_preview_long_side)
        )
        bounds_header = json.dumps(bounds, separators=(",", ":"))
        media_type = "image/png" if look.bg_type == "transparent" else "image/jpeg"
        base_headers = {
            "Cache-Control": "no-store",
            "X-Card-Bounds": bounds_header,
            "X-Card-Key": cache_key,
        }

        cached = runtime.card_preview_cache.get(cache_key)
        if cached is not None:
            return Response(content=cached, media_type=media_type, headers={**base_headers, "X-Card-Ms": "0"})

        with runtime.card_render_lock:
            with runtime.seq_lock:
                current = runtime.latest_seq.get(req.client_id)
                if current is not None and req.seq < current:
                    return Response(status_code=409)
            cached = runtime.card_preview_cache.get(cache_key)
            if cached is not None:
                return Response(
                    content=cached, media_type=media_type, headers={**base_headers, "X-Card-Ms": "0"}
                )
            started = time.perf_counter()
            try:
                image = render_card(
                    logo_image, look, preview_resolution(look, settings.card_preview_long_side)
                )
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"Card preview failed: {exc}") from exc
            buffer = io.BytesIO()
            if look.bg_type == "transparent":
                image.save(buffer, "PNG")
            else:
                image.convert("RGB").save(
                    buffer, "JPEG", quality=settings.preview_quality, optimize=False
                )
            data = buffer.getvalue()
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            runtime.card_preview_cache.put(cache_key, data)

        return Response(
            content=data,
            media_type=media_type,
            headers={**base_headers, "X-Card-Ms": str(elapsed_ms)},
        )

    @app.post("/api/card/render")
    def card_render(req: CardRenderRequest) -> dict[str, Any]:
        logo_image, logo_info = _resolve_card_logo(runtime, req.logo_ref, req.logo_token)
        try:
            look = req.look.to_look()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ext = look.format
        resolved_output_root = settings.output_dir.resolve()
        out_slug = logo_info["slug"]
        out_stem = look.stem

        def work(progress):  # type: ignore[no-untyped-def]
            progress(f"Drawing {req.resolution} card", 0.2)
            card = render_card(logo_image, look, req.resolution)
            progress("Writing image file", 0.8)
            out_dir = (settings.output_dir / "cards" / out_slug).resolve()
            try:
                out_dir.relative_to(resolved_output_root)
            except ValueError as exc:
                raise RuntimeError("Output directory escaped the Studio output folder") from exc
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / f"{out_stem}_{req.resolution}.{ext}"
            saved = save_card(card, path, ext, jpeg_quality=look.jpeg_quality)
            saved_resolved = saved.resolve()
            try:
                rel = saved_resolved.relative_to(resolved_output_root).as_posix()
            except ValueError as exc:
                raise RuntimeError("Rendered file escaped the output directory") from exc
            factor = 2.0 if req.resolution == "4k" else 1.0
            return {
                "path": str(saved_resolved),
                "relative_path": rel,
                "file_name": saved_resolved.name,
                "format": ext,
                "resolution": req.resolution,
                "width": card.width,
                "height": card.height,
                "bytes": saved_resolved.stat().st_size,
                "logo_name": logo_info["name"],
                "logo_slug": out_slug,
                "aspect": look.aspect,
                "bg_spec": look.bg_spec,
                "logo_bounds": card_logo_bounds(logo_image, look, factor),
            }

        job_id = runtime.jobs.submit("card_render", work)
        return {"job_id": job_id}

    @app.get("/api/card-recipes")
    def get_card_recipes() -> dict[str, Any]:
        return {"recipes": list_card_recipes(settings.recipes_dir)}

    @app.post("/api/card-recipes")
    def post_card_recipe(req: CardRecipeRequest) -> dict[str, Any]:
        try:
            recipe = save_card_recipe(settings.recipes_dir, req.name, req.look.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"recipe": recipe, "recipes": list_card_recipes(settings.recipes_dir)}

    @app.delete("/api/card-recipes/{recipe_id}")
    def remove_card_recipe(recipe_id: str) -> dict[str, Any]:
        try:
            removed = delete_card_recipe(settings.recipes_dir, recipe_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not removed:
            raise HTTPException(status_code=404, detail="Card look not found")
        return {"deleted": recipe_id, "recipes": list_card_recipes(settings.recipes_dir)}

    @app.get("/api/jobs/{job_id}/file")
    def job_file(job_id: str, download: bool = False) -> FileResponse:
        job = runtime.jobs.get(job_id)
        if not job or job.get("status") != "done" or job.get("kind") not in ("render", "card_render"):
            raise HTTPException(status_code=404, detail="Rendered file not found")
        result = job.get("result") or {}
        raw_path = result.get("path")
        if not raw_path:
            raise HTTPException(status_code=404, detail="Rendered file not found")
        path = Path(raw_path).resolve()
        try:
            path.relative_to(settings.output_dir.resolve())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="Rendered file not found") from exc
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Rendered file not found")
        media_type = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        if download:
            return FileResponse(path, media_type=media_type, filename=path.name)
        return FileResponse(path, media_type=media_type)

    if ASSETS_DIR.is_dir():
        app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        page = ASSETS_DIR / "index.html"
        if not page.is_file():
            raise HTTPException(status_code=500, detail="Studio assets are missing")
        return FileResponse(page, media_type="text/html")

    @app.exception_handler(404)
    async def not_found_handler(request: Any, exc: Any) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": getattr(exc, "detail", "Not found")})

    return app
