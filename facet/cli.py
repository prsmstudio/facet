"""Facet command line interface."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Sequence

from . import __version__
from .catalog import build_catalog, write_catalog
from .config import list_presets, load_preset
from .paths import default_collections_dir, project_root, recipes_dir, studio_output_dir
from .pipeline import render_preset

# Media lives on the ``media`` branch of prsmstudio/facet (collections/), so
# asset paths are appended to that folder's jsDelivr URL.
DEFAULT_BASE_URL = "https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections"


def _parse_accent(value: str) -> list[int]:
    try:
        parts = [int(p.strip()) for p in value.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("accent must be three comma-separated integers, e.g. 229,9,20") from exc
    if len(parts) != 3 or any(not 0 <= c <= 255 for c in parts):
        raise argparse.ArgumentTypeError("accent must be three integers between 0 and 255")
    return parts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="facet",
        description="Facet — cinematic media backdrops by PRSM Studio",
    )
    parser.add_argument("--version", action="version", version=f"facet {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- render -----------------------------------------------------------
    r = sub.add_parser("render", help="Render backdrops for one preset")
    r.add_argument("--id", nargs="+", default=None, help="TMDb ID(s); append -movies or -tv to filter")
    r.add_argument(
        "--type",
        dest="id_type",
        default=None,
        help="network | provider | company | genre | keyword | collection | person | director | curated",
    )
    r.add_argument("--preset", default="t2", help="Preset name in presets/ or path to a JSON preset (default: t2)")
    r.add_argument(
        "--url",
        default=None,
        help="Letterboxd list URL, or MDBList URL / 'username/list-slug'",
    )
    r.add_argument(
        "--sort",
        default="score.desc",
        help="MDBList sort, e.g. imdbrating.desc or score.desc (Letterboxd keeps list order)",
    )
    r.add_argument("--output", default=None, help="Explicit output directory (overrides collections layout)")
    r.add_argument("--collections", default=None, help="Collections base directory (default: ./collections)")
    r.add_argument("--no-gradient", action="store_true", help="Disable gradient/glow overlay")
    r.add_argument("--format", choices=["jpg", "png"], default=None, help="Output format (default: preset value)")
    r.add_argument("--res", choices=["both", "1080p", "4k"], default="both", help="Resolution(s) to render (default: both)")
    r.add_argument("--accent", type=_parse_accent, default=None, help="Override accent RGB, e.g. 229,9,20")
    r.set_defaults(func=_cmd_render)

    # ---- catalog ----------------------------------------------------------
    c = sub.add_parser("catalog", help="Generate catalog.json by scanning collections/")
    c.add_argument("--collections", default=None, help="Collections directory (default: ./collections)")
    c.add_argument("--out", default=str(project_root() / "catalog.json"), help="Catalog JSON output path")
    c.add_argument("--site", default=None, help="Optional site directory to also write catalog.json into")
    c.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="CDN base URL of the collections folder (asset paths are appended)",
    )
    c.add_argument(
        "--tracked-only",
        action="store_true",
        help="Only index files tracked by git (skips unpublished local renders)",
    )
    c.set_defaults(func=_cmd_catalog)

    # ---- studio -----------------------------------------------------------
    s = sub.add_parser("studio", help="Launch the local browser Studio for tuning and rendering")
    s.add_argument("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1, local only)")
    s.add_argument("--port", type=int, default=8787, help="Port (default: 8787)")
    s.add_argument("--no-open", action="store_true", help="Do not open the browser automatically")
    s.add_argument("--output-dir", default=None, help="Final render folder (default: ./studio-output)")
    s.add_argument("--recipes-dir", default=None, help="Saved looks folder (default: ./recipes)")
    s.set_defaults(func=_cmd_studio)

    # ---- periodic ---------------------------------------------------------
    q = sub.add_parser(
        "periodic", help="Render the next batch of the periodic backdrop queue"
    )
    q.add_argument(
        "--config",
        default=None,
        help="Periodic queue config (default: ./periodic.json)",
    )
    q.add_argument(
        "--collections",
        default=None,
        help="Collections directory to render into (default: ./collections)",
    )
    q.add_argument(
        "--state",
        default=None,
        help="Cursor file (default: periodic-state.json next to --collections)",
    )
    q.add_argument(
        "--lane",
        action="append",
        default=None,
        metavar="NAME",
        help="Periodic lane to run (repeat for several; default: all lanes)",
    )
    q.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Override batch_size for every selected lane on this run",
    )
    q.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the selected batch without rendering or moving the cursor",
    )
    q.set_defaults(func=_cmd_periodic)

    # ---- directors --------------------------------------------------------
    d = sub.add_parser(
        "directors",
        help="Render curated directors from directors.json (outside periodic rotation)",
    )
    d.add_argument(
        "--config",
        default=None,
        help="Director manifest (default: ./directors.json)",
    )
    d.add_argument(
        "--name",
        action="append",
        default=None,
        metavar="NAME",
        help="Render only this director (repeatable; must be listed in the manifest)",
    )
    d.add_argument(
        "--preset",
        action="append",
        default=None,
        metavar="NAME",
        help="Preset name to render (repeatable; default: all four; sparse directors auto-use the *_big variants)",
    )
    d.add_argument(
        "--res",
        choices=["both", "1080p", "4k"],
        default="both",
        help="Resolution(s) to render (default: both)",
    )
    d.add_argument(
        "--collections",
        default=None,
        help="Collections base directory (default: ./collections)",
    )
    d.add_argument(
        "--missing",
        action="store_true",
        help="Skip director/preset pairs whose backdrop files already exist",
    )
    d.add_argument(
        "--dry-run",
        action="store_true",
        help="List the directors that would be rendered without rendering",
    )
    d.set_defaults(func=_cmd_directors)

    # ---- presets ----------------------------------------------------------
    p = sub.add_parser("presets", help="List available presets or print one as JSON")
    p.add_argument("name", nargs="?", default=None, help="Preset name to print")
    p.set_defaults(func=_cmd_presets)

    return parser


def _cmd_render(args: argparse.Namespace) -> int:
    try:
        preset = load_preset(args.preset)
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"  ✗ {exc}") from exc
    if args.format:
        preset.image_ext = args.format
    tmdb_ids = args.id
    if args.id_type == "curated" and tmdb_ids:
        tmdb_ids = [str(tmdb_ids[0])]
    render_preset(
        tmdb_ids,
        args.id_type,
        args.url,
        preset,
        sort=args.sort,
        output=args.output,
        collections_dir=args.collections,
        show_gradient=not args.no_gradient,
        fmt=args.format,
        resolution=args.res,
        accent_override=args.accent,
    )
    return 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    collections_dir = Path(args.collections) if args.collections else default_collections_dir()
    try:
        catalog = build_catalog(
            collections_dir, args.base_url, tracked_only=args.tracked_only
        )
    except (FileNotFoundError, RuntimeError) as exc:
        raise SystemExit(f"  ✗ {exc}") from exc
    paths = write_catalog(catalog, args.out, site_dir=args.site)
    counts = catalog["counts"]
    print(
        f"  ✓ Catalog written: {counts['items']} items, {counts['backdrops']} backdrops, "
        f"{counts['logos']} logos, {counts['cards']} cards"
    )
    for path in paths:
        print(f"    - {path}  ({path.stat().st_size / 1024:.0f} KB)")
    return 0


def _cmd_periodic(args: argparse.Namespace) -> int:
    from .periodic import load_plan, run_periodic

    collections = Path(args.collections) if args.collections else default_collections_dir()
    try:
        plan = load_plan(args.config)
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"  ? {exc}") from exc
    if args.batch_size is not None and args.batch_size < 1:
        raise SystemExit("  ? --batch-size must be at least 1")
    if not args.dry_run and not os.getenv("TMDB_API_KEY"):
        raise SystemExit(
            "  ? TMDB_API_KEY is missing. Add it to .env locally, or define the "
            "repository secret TMDB_API_KEY for the Periodic backdrops workflow."
        )
    try:
        result = run_periodic(
            plan,
            collections,
            args.state,
            lanes=args.lane,
            batch_size=args.batch_size,
            dry_run=args.dry_run,
        )
    except (OSError, ValueError) as exc:
        raise SystemExit(f"  ? {exc}") from exc

    if not result.lanes:
        print("  No periodic lanes selected.")
        return 0
    if result.dry_run:
        for lane in result.lanes:
            if lane.queue_length == 0:
                print(
                    f"  Periodic [{lane.name}] queue is empty: add sources to periodic.json or "
                    "populate collections first."
                )
                continue
            print(
                f"  Periodic [{lane.name}] queue: {lane.queue_length} source(s), cursor "
                f"{lane.cursor} -> {lane.next_cursor}"
            )
            if lane.batch:
                labels = ", ".join(source.label() for source in lane.batch)
                print(f"  Batch ({len(lane.batch)}): {labels}")
        return 0

    for lane in result.lanes:
        if not lane.batch:
            if lane.queue_length == 0:
                print(
                    f"  Periodic [{lane.name}] queue is empty: add sources to periodic.json or "
                    "populate collections first."
                )
            continue
        labels = ", ".join(source.label() for source in lane.batch)
        print(
            f"\n  Periodic [{lane.name}] batch ({len(lane.batch)} of {lane.queue_length}): {labels}\n"
            f"  Presets: {', '.join(plan.presets)}  Resolutions: {'+'.join(plan.resolutions)}"
        )
        print(
            f"  Rendered {len(lane.saved)} file(s) into {collections} - "
            f"{len(lane.failures)} failed; next cursor {lane.next_cursor}"
        )
        if lane.all_failed:
            print("  Every render in this batch failed; the cursor was not moved.")
    return 1 if result.all_failed else 0


def _cmd_directors(args: argparse.Namespace) -> int:
    from .directors import DEFAULT_DIRECTOR_PRESETS, load_directors, render_directors

    try:
        names = load_directors(args.config)
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"  ? {exc}") from exc

    if args.name:
        wanted = {str(name).strip().casefold() for name in args.name if str(name).strip()}
        known = {name.casefold() for name in names}
        unknown = sorted(name for name in wanted if name not in known)
        if unknown:
            raise SystemExit(
                f"  ? Director(s) not in the manifest: {', '.join(unknown)}"
            )
        names = [name for name in names if name.casefold() in wanted]

    presets = list(dict.fromkeys(args.preset or DEFAULT_DIRECTOR_PRESETS))
    try:
        for preset_name in presets:
            load_preset(preset_name)
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"  ? {exc}") from exc

    if args.dry_run:
        print(f"  Curated directors ({len(names)}): {', '.join(names)}")
        print(f"  Presets: {', '.join(presets)}  Resolutions: {args.res}")
        return 0

    if not os.getenv("TMDB_API_KEY"):
        raise SystemExit("  ? TMDB_API_KEY is missing. Add it to .env.")

    collections = Path(args.collections) if args.collections else default_collections_dir()
    result = render_directors(
        names,
        collections_dir=collections,
        presets=presets,
        resolution=args.res,
        only_missing=args.missing,
    )
    print(
        f"\n  Rendered {len(result.saved)} file(s) into {collections} - "
        f"{len(result.failures)} failed, {len(result.skipped)} skipped."
    )
    return 1 if result.failures and not result.saved else 0


def _cmd_studio(args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from .studio.app import StudioSettings, create_app
    except ImportError as exc:
        raise SystemExit(
            "  ✗ Studio dependencies are missing. Run `pip install -e .` (or install fastapi and uvicorn)."
        ) from exc

    if not 1 <= args.port <= 65535:
        raise SystemExit("  ✗ --port must be between 1 and 65535")

    settings = StudioSettings(
        recipes_dir=Path(args.recipes_dir) if args.recipes_dir else recipes_dir(),
        output_dir=Path(args.output_dir) if args.output_dir else studio_output_dir(),
    )
    app = create_app(settings)
    host = args.host
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{display_host}:{args.port}/"

    print("  ◈ Facet Studio")
    print(f"    {url}")
    print(f"    looks   {settings.recipes_dir}")
    print(f"    renders {settings.output_dir}")
    print("    Local process only — API keys stay here. Ctrl+C to stop.\n")

    if not args.no_open:
        def _open_browser() -> None:
            time.sleep(0.8)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        threading.Thread(target=_open_browser, daemon=True).start()

    try:
        uvicorn.run(app, host=host, port=args.port, log_level="warning")
    except KeyboardInterrupt:
        print("\n  Studio stopped.")
    return 0


def _cmd_presets(args: argparse.Namespace) -> int:
    if args.name:
        try:
            preset = load_preset(args.name)
        except (FileNotFoundError, ValueError) as exc:
            raise SystemExit(f"  ✗ {exc}") from exc
        print(json.dumps(preset.to_dict(), indent=2))
        return 0
    names = list_presets()
    if not names:
        print("  No presets found.")
        return 1
    for name in names:
        preset = load_preset(name)
        print(f"  {name:<10} layout={preset.layout}  stem={preset.output_stem}  score={preset.score_mode}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n  Cancelled.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
