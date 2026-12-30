# Facet

**Cinematic media backdrops and brand logo cards by [PRSM Studio](https://github.com/prsmstudio).**

Facet turns TMDb metadata into faceted wallpaper collages - four stable compositions, two resolutions and direct image links your media apps can use - and ships a local browser Studio for tuning new looks and composing brand logo cards without touching code.

[Browse the gallery](https://prsmstudio.github.io/facet/) · [Explore the Studio](https://prsmstudio.github.io/facet/studio.html) · [Run it locally](#quick-start)

> Previously four stand-alone scripts (`backdrop_T1.py`, `backdrop_T1_flat.py`, `backdrop_T2.py`, `backdrop_T2_flat.py`) in `prism-wallpapers`. Facet keeps the exact same look and output paths while sharing one renderer, JSON presets, a catalog generator and a static gallery.

## Gallery

![Facet — every title, cut to fit.](docs/preview-hero.jpg)

| Catalog | Detail & direct links |
| --- | --- |
| ![Facet catalog](docs/preview-catalog.jpg) | ![Facet lightbox](docs/preview-lightbox.jpg) |

**139 collections · 1112 backdrops · 294 logos · 870 cards**, including 20 curated director walls (sparse filmographies use a big landscape-poster look), published from the `media` branch of `prsmstudio/facet`, served through jsDelivr and kept fresh by a daily two-lane Periodic backdrops workflow with monthly history compaction. Directors live outside the rotation and can be refreshed on demand with `facet directors`. The static gallery in `site/` offers search, category filters, composition and resolution switches, a keyboard-friendly lightbox and one-click copy for every 1080p/4K direct link. No install, no keys, no build step.

[Open the live gallery](https://prsmstudio.github.io/facet/) · [Catalog & static gallery](#catalog--static-gallery) · [Output layout & direct links](#output-layout--direct-links)

## Studio

| Backdrop workbench | Logo cards |
| --- | --- |
| ![Facet Studio — backdrop workbench](docs/preview-studio.jpg) | ![Facet Studio — logo cards workbench](docs/preview-studio-cards.jpg) |

`facet studio` starts a local FastAPI workbench on `127.0.0.1:8787` that renders every preview and final frame with the same Python engine as the CLI. Bring any TMDb source — networks, providers, studios, people, directors, genres, keywords, collections, curated charts — or import a public Letterboxd or MDBList list, then shape camera, grid, focus, depth of field and light against a live preview, save the look as a reusable recipe and render 1080p or 4K finals. Switch to **Logo cards** to turn the shared brand library into landscape, square or portrait cards with five background styles and drag-to-place logos. No account, no cloud render, and API keys never leave your machine.

[Open the Studio showcase](https://prsmstudio.github.io/facet/studio.html) · [Install & launch](#quick-start) · [Studio UI reference](#studio-ui)

---

## Contents

- [Gallery](#gallery)
- [Studio](#studio)
- [Quick start](#quick-start)
- [Render backdrops](#render-backdrops)
- [Presets & tuning](#presets--tuning)
- [Studio UI](#studio-ui)
- [Output layout & direct links](#output-layout--direct-links)
- [Catalog & static gallery](#catalog--static-gallery)
- [Project layout](#project-layout)
- [Tests](#tests)
- [Presets reference](#presets-reference)
- [What changed from prism-wallpapers](#what-changed-from-prism-wallpapers)
- [Roadmap](#roadmap)
- [Credits](#credits)

---

## Quick start

Requirements: **Python 3.10+** (tested on 3.12) and an API key from [TMDb](https://www.themoviedb.org/settings/api). `FANART_API_KEY` and `MDBLIST_API_KEY` are optional (Fanart improves artwork quality; MDBList enables MDBList `--url` imports and Studio MDBList sources). Public **Letterboxd** lists need only `TMDB_API_KEY`: Facet reads the public list pages and matches each entry to TMDb. `pip install -e .` includes the FastAPI/uvicorn dependencies for `facet studio`.

```bash
cd facet
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -e .

cp .env.example .env   # then fill in TMDB_API_KEY (and optional keys)
facet --version
facet presets
facet studio           # local workbench at http://127.0.0.1:8787
```

`.env` and `.tmdb_cache/` are git-ignored. Never commit your keys.

---

## Render backdrops

```bash
# One composition for a network
facet render --id 213 --type network --preset t2

# All four compositions at 1080p into a custom folder
facet render --id 213 --type network --preset t2_flat --res 1080p --output out/netflix

# Curated lists: popular | trending | top_rated | upcoming
facet render --id trending --type curated --preset t1_flat

# Keyword, person, movie collection, or a director's films
facet render --id 9715 --type keyword --preset t2
facet render --id 287 --type person --preset t1_flat
facet render --id 1241 --type collection --preset t2_flat
facet render --id 525 --type director --preset t2

# Movies-only or TV-only variants for companies / genres / providers
facet render --id 28-tv --type genre --preset t2
facet render --id 213-movies --type network --preset t1

# Several IDs merge into one collage (e.g. HBO + HBO Max)
facet render --id 49 8304 --type network --preset t2

# Import a public Letterboxd list (no API key; list order is kept)
facet render --url "https://letterboxd.com/username/list/my-list/" --preset t2_flat

# Import a public MDBList
facet render --url "https://mdblist.com/lists/username/my-list" --sort imdbrating.desc --preset t2_flat

# PNG output, custom glow colour, no gradient overlay
facet render --id 41077 --type company --preset t2 --format png --accent 229,9,20 --no-gradient
```

Entity types: `network`, `provider`, `company` (alias `production_company`), `genre`, `keyword`, `person`, `director`, `collection`, `curated`. IDs are TMDb IDs; append `-movies` or `-tv` to restrict the media type. People combine films and series; directors pool only films they directed, ranked by TMDb popularity; collections are films only. Watch providers use `TMDB_WATCH_REGION` (default `US`).

List imports (`--url`) are auto-detected by host: a `letterboxd.com/<user>/list/<slug>/` URL (or `user/list/slug`) reads the public Letterboxd list in its own order, while an `mdblist.com/lists/<user>/<slug>` URL (or `user/slug`) uses the MDBList API and `--sort`. Both resolve entries to TMDb items, apply the safety filter and require only `TMDB_API_KEY` for Letterboxd (`MDBLIST_API_KEY` is also needed for MDBList). Private Letterboxd lists cannot be imported.

### Curated director collections

[`directors.json`](directors.json) is a plain manifest of director names (clean names only — no annotations, IDs or notes). `facet directors` resolves each name to a TMDb person and renders that director's popular films as presets, writing to `directors/<tmdb-person-id>-<slug>/backdrops/`:

```bash
facet directors --dry-run                              # list the manifest and presets
facet directors --name "Wes Anderson"                  # one director (repeatable)
facet directors --missing --collections .media/collections   # refresh only absent files in the media checkout
facet directors --preset t1 --preset t2_flat --res 4k  # choose presets and resolutions
```

Directors are deliberately **not** part of the periodic rotation or `periodic.json`; they are curated once and refreshed on demand when the manifest changes or a director's popular films should be regenerated. The shipped gallery includes all 20 entries from `directors.json` (160 backdrops across the four presets and two resolutions).

Directors with **24 or fewer directed titles** automatically switch to the sparse **big landscape look** (`t1_big`, `t1_big_flat`, `t2_big`, `t2_big_flat`): the same canonical output stems (`t1`, `t1_flat`, `t2`, `t2_flat`) but much larger tiles (760 px landscape in T1, 700 x 460 mixed in T2 at 1080p) with a wider focal priority pool (`priority_cutoff: 0.6`), so a short filmography fills the frame with a few large posters instead of a wall of tiny repeats. Denser filmographies keep the standard presets; pass a `*_big` preset explicitly to force the sparse look for any director.

### Safety filter

Every TMDb, MDBList and Letterboxd result passes `is_blocked()` before any artwork is fetched:

- **TMDb `adult` flag, manual ID blocklist (`BLOCKED_IDS`) and low engagement** (few votes and low popularity).
- **Text rules** on title fields and overview: word-boundary adult/porn/erotic terms (`porn`, `hentai`, `nsfw`, `erotic`, `bdsm`, `ecchi`, `nymphomaniac`, …), multi-word phrases (`adult film`, `sex worker`, `sex tape`, `erotic thriller`, `strip club`, `call girl`, …), and JAV-style code patterns checked against titles only (so overviews mentioning `COVID-19` are not blocked).
- **High-signal TMDb keyword IDs** (`BLOCKED_KEYWORD_IDS`): discover sources send them as `without_keywords` so blocked titles are excluded up front; curated charts, person credits, collections, director credits, resolved Letterboxd titles and resolved MDBList items fetch each candidate's `/keywords` and pass them to `is_blocked()`. This rejects porn-industry titles (docs and dramas included) and explicit titles where sex is a central theme while deliberately ignoring broad tags (`sex`, `nudity`, `prostitution`, `masturbation`, `eroticism`, `pornography`, `fetish`, `threesome`, …) that tag ordinary romance and drama.

| Flag | Description |
| --- | --- |
| `--id ID [ID ...]` | TMDb ID(s) |
| `--type TYPE` | `network`, `provider`, `company`, `genre`, `keyword`, `person`, `director`, `collection`, `curated` |
| `--preset NAME_OR_PATH` | Preset name in `presets/` or path to a JSON file |
| `--url URL` | Letterboxd list URL / `user/list/slug`, or MDBList URL / `user/slug` |
| `--sort ORDER` | MDBList sort, default `score.desc` (ignored for Letterboxd, which keeps list order) |
| `--output DIR` | Explicit output folder (overrides collections layout) |
| `--collections DIR` | Collections base directory (default `./collections`) |
| `--res both\|1080p\|4k` | Resolutions to render, default `both` |
| `--format jpg\|png` | Output format (default: preset `image_ext`) |
| `--accent R,G,B` | Override the accent glow colour |
| `--no-gradient` | Disable fade + glow overlay |
| `--preset` | Name or path; default `t2` |

Existing caches can be reused without copying them. Point Facet at the old cache or collections once:

```bash
# PowerShell
$env:FACET_CACHE_DIR = "F:\Videos\MOVIES & TV\.scripts\prism-wallpapers\.tmdb_cache"
$env:FACET_COLLECTIONS_DIR = "F:\Videos\MOVIES & TV\.scripts\prism-wallpapers\collections"
```

Or pass `--collections <dir>` to `render` / `catalog`.

---

## Presets & tuning

Every render is driven by a `Preset` (see [`facet/config.py`](facet/config.py)); the four standard presets plus four sparse-director big variants are plain JSON files in [`presets/`](presets):

| Preset | Layout | Output stem | Camera | Score |
| --- | --- | --- | --- | --- |
| `t1` | T1 - landscape grid | `t1` | perspective, tilt -10° | `recency_bonus` |
| `t1_flat` | T1 - landscape grid | `t1_flat` | flat tilt -10° + pan (no perspective warp) | `recency_bonus` |
| `t2` | T2 - mixed portrait/landscape columns | `t2` | perspective, tilt -10° | `sqrt_age` |
| `t2_flat` | T2 - mixed columns | `t2_flat` | flat tilt -10° + pan (no perspective warp) | `sqrt_age` |
| `t1_big` | T1 - big landscape grid (760 px) | `t1` | same as `t1` | `recency_bonus` |
| `t1_big_flat` | T1 - big landscape grid (760 px) | `t1_flat` | same as `t1_flat` | `recency_bonus` |
| `t2_big` | T2 - big mixed columns (700 x 460 px) | `t2` | same as `t2` | `sqrt_age` |
| `t2_big_flat` | T2 - big mixed columns (700 x 460 px) | `t2_flat` | same as `t2_flat` | `sqrt_age` |

The `*_big` presets share the canonical output stems so sparse directors still expose the standard `t1`/`t1_flat`/`t2`/`t2_flat` variants in the catalog; `facet directors` selects them automatically for filmographies of 24 or fewer directed titles.

Tune perspective and blur by editing a JSON preset (or copying it first):

```json
{
  "tilt_deg": -10,
  "pov_x": 1.0,
  "pov_y": -1.0,
  "warp_strength": 1.0,
  "offset_x": 170,
  "offset_y": -80,
  "dof_blur_max": 10.0,
  "dof_focus_x": 0.75,
  "dof_focus_y": 0.25,
  "dof_falloff": 1.5,
  "focus_x": 0.7,
  "focus_y": 0.2,
  "focus_radius": 0.35,
  "fade_left": 0.3,
  "fade_right": 1.0
}
```

- **Perspective mode** is active when `pov_x` or `pov_y` is non-zero (`-1…1`). `warp_strength` is a normalized `0–1` keystone strength: `1.0` is the full perspective look (an 18.5% corner inset at `|pov| = 1`). Facet automatically tiles extra posters around the frame so deep perspective stays filled all the way to the vanishing point instead of exposing black corners.
- **Flat mode** is active when `pov_x == 0` and `pov_y == 0`. Then `tilt_deg` rotates the frame and `offset_x` / `offset_y` pan in 1080p pixels (scaled ×2 for 4K). The flat presets keep the legacy flat treatment: `tilt_deg: -10` with offsets `170/-80` (`t1_flat`) and `335/100` (`t2_flat`), while perspective is disabled (`warp_strength: 0`). Set tilt and offsets to `0` for a level grid.
- **Depth of field**: `dof_blur_max` is the blur radius in pixels at 1080p (doubled for 4K); `dof_focus_x/y` is the sharp point in normalized canvas coordinates; `dof_falloff` controls how quickly blur ramps up. Set `dof_blur_max` to `0` to disable.
- **Focal cluster**: the best-scored titles are placed where `focus_x`, `focus_y`, `focus_radius` point (`focus_radius` is normalized to canvas width). `priority_cutoff` is the share of top titles reserved for focal tiles.
- **T2 columns**: `col_pattern` alternates `"L"` (landscape) and `"P"` (portrait); `random_aspect_chance` flips a tile's format; `col_stagger` shifts odd columns down; `shuffle_seed` keeps layouts reproducible.

Save a custom preset as `presets/my_look.json` and render with `facet render --preset presets/my_look.json …`. `output_stem` controls the filename (`<stem>_<resolution>.<ext>`) and is automatically indexed by the catalog even for custom variant names.

`facet presets` lists available presets; `facet presets t2_flat` prints one as JSON.

---

## Studio UI

`facet studio` starts a local FastAPI server on `127.0.0.1:8787`, opens your browser, and renders every preview and final frame with the same Python engine as the CLI. It is a local workbench only: no accounts, no hosting, and API keys stay inside the Python process (the page can only see whether each key is present).

```bash
facet studio
# → http://127.0.0.1:8787/ opens automatically

# Keep the tab manual, use another port, and keep working files apart
facet studio --no-open --port 8790 --recipes-dir looks --output-dir renders
```

| Option | Default | Description |
| --- | --- | --- |
| `--host` | `127.0.0.1` | Bind address. Keep the loopback default unless you intentionally need LAN access. |
| `--port` | `8787` | Local port |
| `--no-open` | off | Do not open the default browser |
| `--recipes-dir DIR` | `./recipes` | Where saved looks (recipe JSON files) are written |
| `--output-dir DIR` | `./studio-output` | Where final renders are written |

![Facet Studio — backdrop workbench](docs/preview-studio.jpg)

### Sources

- **TMDb entities:** network, streaming provider, studio/company, person, director, keyword, genre and movie collection. Enter any numeric TMDb ID directly, or search by name for providers, companies, people, directors, keywords, collections and genres. TMDb has no network search endpoint, so a network always needs its ID; the type hint shows an example (`213` is Netflix). Watch providers follow `TMDB_WATCH_REGION` (default `US`). **Director** pools only films the person directed, ranked by TMDb popularity; directing credits sort first in search, while actor-directors remain selectable.
- **Curated charts:** `popular`, `trending`, `top_rated`, `upcoming-movies`.
- **Letterboxd:** paste a public list URL such as `https://letterboxd.com/<user>/list/<slug>/`. No extra API key is needed — Facet reads the public list pages, matches entries to TMDb by title and year (with the film page's TMDb ID as fallback) and preserves the list's own order. Private lists return a clear error.
- **MDBList:** paste a public list URL such as `https://mdblist.com/lists/<user>/<slug>`. Requires `MDBLIST_API_KEY`; list entries are resolved to TMDb items through their IMDb IDs.
- **Media filter:** Film & TV applies the same `-movies` / `-tv` restrictions as the CLI. People pool films and series together; directors and movie collections are films only, so the media filter is hidden for them (and requests that send a media value are normalised to All).
- If an ID is invalid or a source has no artwork, the error card keeps the previous source and preview intact. Prepared artwork is cached in memory for the two most recent sources; older sources reload automatically when needed.

### Tuning and looks

- Controls are direct optical parameters, grouped as **Camera**, **Grid**, **Focus**, **Depth of field**, **Light** and **Output**. **Perspective** uses `pov_x`, `pov_y` and `warp_strength`; **Flat tilt & pan** rotates the whole grid (`tilt_deg`) and pans it (`offset_x`, `offset_y`) with no warp.
- Camera and arrangement are independent: either **Perspective** or **Flat tilt & pan** works with either **Wide grid** or **Mixed columns**. The four shipped presets appear as starting looks (`t1`, `t1_flat`, `t2`, `t2_flat`), not as fixed modes; the first adjustment turns the draft into a custom look. **Reset look** returns to the default mixed/angled look (`t2`).
- **Save look** writes a plain `Preset` JSON file to `recipes/<id>.json`, using the same schema as `presets/`. Load it in Studio, or render it from the CLI:

  ```bash
  facet render --preset recipes/neon-drift.json --id 9715 --type keyword --res 1080p
  ```

- **Fades and glow overlay** is a render-time toggle and is deliberately not stored in a recipe; the recipe stores the fade/glow values and accent colour, while Studio remembers the per-browser toggle in `localStorage`.
- Previews are 1280×720 JPEGs rendered locally and cached (24 entries). Rapid slider changes carry sequence numbers so stale preview responses are discarded instead of overwriting a newer view.
- **Render final** writes a full-frame 1080p (1920×1080) or 4K (3840×2160) JPG or PNG to `studio-output/<source-slug>/<stem>_<resolution>.<ext>`, then offers open/download from the result dialog. Existing files with the same name are overwritten.
- Draft settings and UI toggles are stored in browser `localStorage` under `facet.studio.v1`. Guides and overlay toggles are UI preferences; saves and renders are explicit actions.

### Logo cards

![Facet Studio — logo cards workbench](docs/preview-studio-cards.jpg)

The header mode switch toggles between **Backdrops** and **Logo cards** (`/#cards`). The card workbench is a separate editor with its own draft storage (`facet.studio.cards.v1`) and the same local-only rules as the backdrop Studio. It ports the legacy `logo_cards.py` background engines to Python/numpy and adds square and portrait canvases plus free logo placement.

- **Logo library:** scans `networks/*/logos/{color,white}/*.png` and `companies/*/logos/{color,white}/*.png` under the collections folder (`FACET_COLLECTIONS_DIR`, default `./collections`). If that folder does not exist, the Studio looks for the sibling `../prism-wallpapers/collections` tree. Browse by brand, search by name, or filter to networks/companies; each logo keeps its color/white variant.
- **Uploads:** drop a file on the current-logo tile or use the upload button (PNG, JPG or WebP, up to 15 MB and 12000 px). Uploads stay in server memory only - a 12-item LRU keyed by content hash - so they disappear when `facet studio` restarts. Uploaded renders go to `cards/uploads/`.
- **Shape:** Landscape 16:9 (1920x1080), Square 1:1 (1080x1080) or Portrait 9:16 (1080x1920). 4K doubles each canvas to 3840x2160, 2160x2160 or 2160x3840.
- **Background:** five legacy-compatible types - **Clear** (transparent), **Solid**, **Linear** gradient (two colours + angle), **Radial** glow (core/outer colours + centre) and **Dual** mesh (two cores + outer colour + both centres). The right rail edits every colour and coordinate; the stage shows a checkerboard for Clear.
- **Placement:** the logo is contained inside the margin box, then scaled, offset and optionally alpha-blended. Edit nudge X/Y (1080p pixels), scale, margin, opacity and trim-transparent-edges (`crop`) with sliders or numeric inputs. On the stage, drag the logo box to place it freely (hold Shift to lock the axis), nudge with the arrow keys (1 px, or 10 px with Shift) and press Home to re-centre. **Centre** resets X/Y; **Reset placement** restores offsets, scale, margin and opacity; **Guides** toggles the margin box, centre mark and logo outline.
- **Starting looks:** Twilight (linear graphite at 45 degrees, the default), Charcoal (radial spotlight), Smoke mesh (dual), Solid black, Warm paper and Transparent. Any edit turns the draft into a custom look.
- **Legacy compatibility:** the background spec line can be copied in the original `logo_cards.py` grammar (`151515`, `linear:151515:282828:45`, `radial:24242c:0f0f13:0.35:0.35`, `dual:2d1d2d:231a3a:0e0914:0.3:0.5:0.7:0.5`, `transparent`). For the five brands that had hand-tuned placement in the legacy script (`6_`, `6219_`, `2552_`, `2739_`, `1112_`), an optional **Apply legacy tweak** row appears; it is never applied automatically.
- **Output:** 1080p or 4K, PNG or JPG (with JPEG quality). Clear cards are PNG-only, so JPG is disabled; Clear previews and renders keep an alpha channel. The output stem is editable (`card_<logo-stem>` by default) and the footer shows the exact destination: `studio-output/cards/<logo-slug>/<stem>_<resolution>.<ext>`, where `<logo-slug>` is `networks-<brand-folder>` or `companies-<brand-folder>` for library logos and `uploads` for uploads. Existing files are overwritten.
- **Live preview:** previews fit a 960 px long side (JPEG for opaque cards, PNG for Clear) and carry the logo bounds back to the stage; rapid edits use sequence numbers so stale previews are discarded. An expired upload token prompts a re-upload.
- **Saved card looks:** **Save look** writes `recipes/cards/<id>.json` as `{"name": ..., "look": {...}}`; load or delete them from the left rail. **Copy recipe JSON** copies the same `{name, look}` payload, and **Copy bg spec** copies the legacy background string. Card looks are Studio-only JSON (not backdrop `Preset` recipes and not a `facet render --preset` input).

Environment overrides: `FACET_RECIPES_DIR` (saved looks and card looks), `FACET_STUDIO_OUTPUT_DIR` (final renders and card renders), `FACET_CACHE_DIR` (TMDb/Fanart/image cache), `FACET_PRESETS_DIR` and `FACET_COLLECTIONS_DIR` (backdrop collections and the card logo library). `recipes/`, `studio-output/`, `.env` and caches are git-ignored.

---

## Output layout & direct links

By default renders are written to `./collections` with a deterministic, URL-safe path:

```
collections/
  <category>/<tmdb-id>[-movies|-tv]-<slug>/backdrops/<variant>_<resolution>.<ext>
  directors/<tmdb-person-id>-<slug>/backdrops/<variant>_<resolution>.<ext>
  curated/<keyword>/backdrops/<variant>_<resolution>.<ext>
  mdblist/<list-label>/backdrops/<variant>_<resolution>.<ext>
  letterboxd/<list-label>/backdrops/<variant>_<resolution>.<ext>
```

For example:

```
collections/networks/213-netflix/backdrops/t2_flat_4k.jpg
collections/directors/525-christopher-nolan/backdrops/t2_4k.jpg
collections/letterboxd/the-awesome-sci-fi-list/backdrops/t1_1080p.jpg
```

Director folders use the TMDb person ID (`525`), so catalog items keep both `tmdb_id` and the director `slug`/`name`. Letterboxd and MDBList folders use a slugified list label from the URL (for example `the-awesome-sci-fi-list`) and have no `tmdb_id`.

Studio final frames go to `studio-output/<source-slug>/<stem>_<resolution>.<ext>`; card workbench renders go to `studio-output/cards/<logo-slug>/<stem>_<resolution>.<ext>` (for example `studio-output/cards/networks-213-netflix/card_213_color_1_1080p.png`). Neither folder is scanned by `facet catalog`.

With the default CDN base URL (media lives in the `media` branch of `prsmstudio/facet`) that becomes:

```
https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections/networks/213-netflix/backdrops/t2_flat_4k.jpg?v=<8-char-hash>
```

Catalog URLs carry a short content-hash query (`?v=…`) computed from the file (git blob ID for clean tracked media, SHA-256 fallback for untracked files, unstaged edits or test trees) so re-rendered assets get a fresh URL that bypasses long-lived browser caches, while untouched assets keep their URL. jsDelivr resolves the path without the query, so the periodic workflow also purges every changed media path through `purge.jsdelivr.net` after pushing `media` and before refreshing the catalog; CDNs and image loaders ignore the query for file lookup.

`--base-url` is the public URL of the **collections folder itself** (the folder containing `networks/`, `curated/`, …); asset paths are appended to it (plus the `?v=` cache-buster). It is not hard-coded in the catalog: point it at jsDelivr, raw GitHub or your own CDN. The legacy `bramst0ne/prism-wallpapers` copy is left untouched; pass `--base-url "https://cdn.jsdelivr.net/gh/bramst0ne/prism-wallpapers@main/collections"` only if you deliberately index that tree instead.

---

## Catalog & static gallery

`facet catalog` scans a collections tree and writes a single machine-readable index:

```bash
# Index the media branch checkout (.media, see Publishing)
# (--tracked-only skips local files that have not been pushed yet)
facet catalog \
  --collections ".media/collections" \
  --tracked-only \
  --out catalog.json --site site

# Explicit base URL (defaults to the prsmstudio/facet@media jsDelivr URL)
facet catalog --site site --base-url "https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections"
```

`--tracked-only` uses `git ls-files` under `--collections` and ignores untracked renders, so every published catalog URL points at a file that actually exists on the CDN. Leave it off when scanning a folder that is not a git work tree.

Each item looks like:

```json
{
  "id": "213-netflix",
  "category": "networks",
  "type": "network",
  "tmdb_id": 213,
  "slug": "netflix",
  "name": "Netflix",
  "assets": {
    "backdrops": {
      "t1": { "4k": "https://…/t1_4k.jpg", "1080p": "https://…/t1_1080p.jpg" },
      "t1_flat": { "4k": "…", "1080p": "…" },
      "t2": { "4k": "…", "1080p": "…" },
      "t2_flat": { "4k": "…", "1080p": "…" }
    },
    "logos": { "color": ["…"], "white": ["…"] },
    "cards": { "transparent": ["…"] }
  }
}
```

Top-level fields: `name`, `studio`, `schema_version`, `base_url`, `generated_at`, `counts` (`items`, `by_category`, `backdrops`, `logos`, `cards`) and `items`.

### Browsing the gallery locally

```bash
facet catalog --collections ".media/collections" --tracked-only --out catalog.json --site site
python -m http.server 8765 --directory site
# open http://127.0.0.1:8765/
```

The committed `catalog.json` uses the default base URL `https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections` and indexes **139 collections · 1112 backdrops · 294 logos · 870 cards**. The gallery itself is plain HTML/CSS/JS in [`site/`](site) and reads `site/catalog.json`. It offers search, category filters, composition and resolution switches, a keyboard-friendly lightbox (`←`/`→` to flip, `/` to focus search), copy-link buttons for every variant and asset, and deep links such as `?v=t2&r=4k&c=networks#item/networks/213-netflix`. No framework, no build step, no API keys in the browser. The page ships the grid-`F` favicon (SVG, ICO fallback and Apple touch icon with cache-busting URLs) plus Open Graph/Twitter preview metadata pointing at `site/og-card.jpg`, and README previews in `docs/` are captured from this gallery and the Studio.

The **Studio** tab opens [`site/studio.html`](https://prsmstudio.github.io/facet/studio.html), a static showcase for the local workbench: mounted Studio screenshots, the six optical dials, Logo cards highlights, a copyable setup terminal and a local-only boundary statement. It is a showcase, not a hosted editor - the real Studio is the FastAPI app you run with `facet studio`, because previews and renders need your machine, your TMDb keys and local files.

### Publishing

- **Media branch:** `collections/` (backdrops, logos and cards) lives on the orphan `media` branch of `prsmstudio/facet`, imported from the legacy `prism-wallpapers` tracked tree. `main` stays small. jsDelivr serves it at `https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections/…`; the legacy `bramst0ne/prism-wallpapers` repo is left untouched.
- **Local media checkout:** `git fetch origin media` then `git worktree add .media media` gives you a local checkout for renders and catalog rebuilds; `.media/` is git-ignored. `facet periodic` renders into `.media/collections` and `facet catalog --collections .media/collections --tracked-only` reindexes it; commit and push from `.media` to publish.
- **Periodic generation:** [`.github/workflows/periodic.yml`](.github/workflows/periodic.yml) runs daily at 03:17 UTC and on demand from **Actions → Periodic backdrops → Run workflow** (inputs `lane` = `all` / `fast` / `monthly`, and optional `batch_size`). `facet periodic` renders the next batch for each selected lane from [`periodic.json`](periodic.json), commits the results to `media`, purges the changed paths from jsDelivr, then rebuilds `catalog.json` and `site/catalog.json` on `main` when assets changed. `periodic-state.json` on `media` holds one independent cursor per lane. If one lane fails after another lane saved files, the saved files are still committed and the catalog refreshed, then the job fails so the error is visible. Add `TMDB_API_KEY` (required) and optionally `FANART_API_KEY` / `MDBLIST_API_KEY` as repository secrets under **Settings → Secrets and variables → Actions**; the workflow's `contents: write` permission is already declared.
- **History compaction:** [`.github/workflows/compact-media.yml`](.github/workflows/compact-media.yml) runs monthly on the 1st at 04:41 UTC (or on demand) and collapses the `media` branch to a single orphan snapshot commit, preserving `.gitattributes`, `periodic-state.json` and every tracked file (it fails before pushing if the tracked file count changes). It shares the `periodic-backdrops` concurrency group with the periodic workflow so a force-push cannot race a batch commit. jsDelivr URLs reference `@media` rather than a commit SHA, so links keep working after compaction.
- **Site:** enable GitHub Pages for `prsmstudio/facet` with **Settings → Pages → Build and deployment → Source: GitHub Actions**. The workflow in [`.github/workflows/pages.yml`](.github/workflows/pages.yml) uploads `site/` and deploys it on every push touching `site/` and after each successful **Periodic backdrops** run. If Pages is disabled, the `Configure Pages` step fails with `Not Found` until it is enabled there. (Branch publishing only supports `/` or `/docs`, which is why the gallery uses an Actions deploy.) GitHub Pages requires a public repo on the Free plan; for a private repo, either make the repo public or connect `site/` to Cloudflare Pages.
- **Curated directors:** the 20 director collections ship from `collections/directors/` on `media` and were produced with `facet directors --collections .media/collections`; sparse filmographies (24 or fewer directed titles) use the big landscape look (`t1_big`/`t2_big` family) while denser ones keep the standard walls. They are intentionally not scheduled by `periodic.yml`; re-run `facet directors` (optionally `--name`, `--missing`, `--preset`, `--res`) and rebuild the catalog when you want to refresh them. Letterboxd and MDBList imports are one-off renders through `facet render --url … --collections .media/collections` or manual copies from Studio output; they are not part of either periodic lane.
- **Scale:** the media branch is about 1.1 GB (1112 backdrops, 294 logos, 870 cards). GitHub soft-limits Pages around 1 GB and works best when large binaries are not churned; the periodic workflow only commits the batch it rendered, and monthly history compaction keeps the `media` git history to one snapshot commit. To offload later, rebuild with a different `--base-url` (for example Cloudflare R2) - no code changes needed.

### Periodic backdrops

`facet periodic` drives scheduled generations:

```bash
facet periodic --dry-run                 # print the next batch for every lane without rendering
facet periodic --lane fast --dry-run    # inspect one lane
facet periodic --collections .media/collections --state .media/periodic-state.json
facet periodic --lane monthly --batch-size 1   # override one lane for a single run
```

- **`periodic.json`:** top-level `presets` (default all four shipped presets) and `resolutions` (`1080p`, `4k`, default both), plus `lanes`. Each lane has `batch_size` (sources per run), optional `every_days` (rotation coverage target used by validation/tests), and `sources` (`{"type": ..., "id": ...}`, where `id` is one ID, a list merged into one collage, or `"*"` to expand to every matching source present in `collections/`). A legacy flat file with top-level `batch_size` and `sources` (no `lanes`) is read as one lane named `default`.
  - **`fast`** (`every_days: 14`, `batch_size: 4`): the four curated charts (`trending`, `popular`, `top_rated`, `upcoming`) followed by every network in `collections/networks/` (38 sources today; new networks join automatically).
  - **`monthly`** (`every_days: 30`, `batch_size: 4`): every company, genre and provider present in `collections/` (36 companies + 22 genres + 23 providers = 81 sources today).
- **Rotation:** each lane keeps its own cursor in `periodic-state.json` next to `collections/` (created on first use), shaped like `{"lanes": {"fast": {"cursor": 5}, "monthly": {"cursor": 0}}}`. A legacy `{"cursor": N}` state file is mapped to the first lane. Each run takes the next `batch_size` sources per selected lane and advances only the cursors of lanes that saved at least one file; reaching the end of a queue wraps to the start. The daily workflow renders both lanes so the `fast` queue completes a full pass within 14 days and `monthly` within 30 days. Override a run with `--lane NAME` (repeatable), `--batch-size N` or the workflow inputs.
- **Outside the rotation:** only entities from `CATEGORY_TYPES` are discovered from `collections/` (`networks`, `providers`, `companies`, `genres`, `keywords`, `collections`, `people`, `curated`). `directors/`, `letterboxd/` and `mdblist/` are skipped by discovery, and `director` / `letterboxd` are not valid `periodic.json` source types; curated directors are rendered separately with `facet directors`.
- **Failures:** a failing source/preset is logged and skipped so the rest of the batch still publishes; if every render for a lane in the batch fails, that lane's cursor is not moved so the next run retries the same batch (other lanes still commit their output, and the CLI/workflow exits non-zero to surface the failure).
- **Output:** renders go through the same `render_preset` pipeline to `collections/<category>/<item>/backdrops/<preset-stem>_<resolution>.<ext>`, using each preset's default format (JPG for the shipped presets).

---

## Project layout

```
facet/
├─ .github/workflows/pages.yml  # deploys site/ to GitHub Pages
├─ .github/workflows/periodic.yml  # daily two-lane Periodic backdrops generations
├─ .github/workflows/compact-media.yml  # monthly media-history compaction
├─ periodic.json             # periodic lanes: batch sizes, presets, resolutions, sources
├─ directors.json            # curated director names (outside the periodic rotation)
├─ presets/                 # JSON presets: t1, t1_flat, t2, t2_flat (+ t1_big/t2_big sparse-director variants)
├─ docs/                    # README preview images
├─ facet/
│  ├─ cli.py                # `facet` entry point (render, directors, periodic, studio, catalog, presets)
│  ├─ config.py             # Preset dataclass + loader
│  ├─ pipeline.py           # title fetch → images → layout → warp → DOF → save
│  ├─ directors.py          # curated director manifest loading, TMDb resolution and batch rendering
│  ├─ periodic.py           # periodic lanes, rotation cursors and batch runner
│  ├─ layout.py             # T1 & T2 tile layout engines (with repeat fallbacks)
│  ├─ render.py             # perspective warp, DOF, gradient, saving
│  ├─ tiles.py              # crop / resize / rounded corners / opacity
│  ├─ scoring.py            # recency_bonus & sqrt_age title ranking
│  ├─ filtering.py          # NSFW text/keyword safety filter + low-engagement rule
│  ├─ catalog.py            # collections scanner + catalog.json writer
│  ├─ cards.py              # logo-card renderer, CardLook, legacy bg specs and hotfixes
│  ├─ paths.py              # project paths + env overrides
│  ├─ sources/              # tmdb.py, fanart.py (disk-cached), images.py, mdblist.py, letterboxd.py
│  └─ studio/               # FastAPI app, jobs, sources, recipes, cards.py logo library, assets/ UI
├─ site/                    # static gallery + Studio showcase (index.html, studio.html, styles.css, studio.css, app.js, studio.js, catalog.json)
├─ tests/                   # stdlib unittest suite (test_facet.py, test_cards.py, test_directors.py, test_periodic.py, test_studio.py)
├─ catalog.json             # catalog generated at repo root
├─ pyproject.toml
└─ README.md
```

The package loads `.env` from the project root on import. Overrides: `FACET_CACHE_DIR`, `FACET_COLLECTIONS_DIR`, `FACET_PRESETS_DIR`, `FACET_RECIPES_DIR`, `FACET_STUDIO_OUTPUT_DIR` and `TMDB_WATCH_REGION`.

---

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

The 142 tests cover presets, safety filtering (text phrases, JAV codes, blocked keyword IDs, false-positive guards for ordinary romance/drama), scoring, layout repeat-fill regressions (single-image T1, exhausted T2 pools), flat vs perspective warp, perspective preimage margins and corner fill, tile-cache parity, catalog scanning/content-hash versions/URLs, git-tracked filtering, and TMDb/MDBList helpers. They also cover Phase 3: keyword/person/collection/provider/director sources (including person combined credits, director movie credits and keyword enrichment/rejection), watch-region handling, Studio source specs and search, MDBList IMDb resolution and keyword rejection, Letterboxd URL parsing, list-page pagination, title/year matching, film-page TMDb fallback, keyword rejection, 404/403/challenge errors, retry and partial-page fallback, preserved list order, recipe persistence and traversal guards, preview caching and stale-sequence handling, render jobs, file-serving/download headers and path guards, and secret non-leakage. Curated-director coverage adds manifest validation, TMDb person resolution, batch rendering into `directors/<id>-<slug>`, sparse-director big-preset selection and canonical output stems, count-failure fallback, failure isolation, `--missing` skipping and `facet directors` CLI behaviour. Logo-card coverage adds legacy bg-spec round-trips, `CardLook` validation and presets, landscape/square/portrait geometry at 1080p and 4K, crop/opacity/scale/margin/offset behaviour, pixel checks against the legacy linear/radial/dual background formulas, PNG/JPG alpha guards, the local logo library and path-traversal guards, upload LRU eviction and thumbnails, card preview caching/stale sequences, card render jobs with file serving, and card recipe persistence. Periodic coverage adds `periodic.json` plan/lane validation, coverage windows, the shipped config, collections source discovery (folders to Facet IDs, curated chart aliases, skipped MDBList/Letterboxd/directors), wildcard expansion and deduplication, per-lane queue building and rotation wrapping, independent cursor persistence/legacy migration and corrupt-state guards, partial/total lane failure handling, dry runs, and `facet periodic` CLI behaviour (including `--lane` and `--batch-size`). They do not require network access.

---

## Presets reference

| Field | Default | Notes |
| --- | --- | --- |
| `name`, `layout`, `output_stem` | `t1` / `t1` / `t1` | `layout` is `t1` or `t2` |
| `score_mode` | `recency_bonus` | `recency_bonus` (T1) or `sqrt_age` (T2) |
| `fetch_count` | `60` | Max titles pulled per render |
| `landscape_w`, `portrait_w` | `400` / `200` (T1: 200 unused) | Tile width at 1080p; ×2 at 4K |
| `gap`, `card_radius` | `8`, `8` | Spacing and corner rounding at 1080p |
| `priority_cutoff` | `0.35` | Top share of images reserved for focal tiles |
| `stagger_axis` | `row` | T1: `row` or `column` |
| `col_pattern` | `["L","P",…]` | T2 column pattern |
| `col_stagger` | `0.35` | T2 odd-column vertical shift (fraction of portrait height) |
| `random_aspect_chance` | `0.35` | T2 chance to flip a tile format |
| `shuffle_seed` | `42` | Deterministic shuffle / layout seed |
| `fade_left`, `fade_right` | `0.3`, `1.0` | Tile opacity ramp from left to right |
| `tilt_deg` | `-10` | Flat-mode rotation (`-10` in flat presets) |
| `offset_x`, `offset_y` | `170`, `-80` | Flat-mode pan in 1080p pixels (`t1_flat`: `170/-80`, `t2_flat`: `335/100`) |
| `pov_x`, `pov_y` | `1.0`, `-1.0` | Perspective POV, `-1…1`; `0,0` enables flat mode |
| `warp_strength` | `1.0` | Perspective keystone strength, `0–1` (`1` = full look; extra posters fill to the vanishing point) |
| `focus_x`, `focus_y`, `focus_radius` | `0.7`, `0.2`, `0.35` | Focal cluster |
| `dof_blur_max` | `10.0` | Max DOF blur radius at 1080p; `0` disables |
| `dof_focus_x`, `dof_focus_y` | `0.75`, `0.25` | Sharp point for DOF |
| `dof_falloff` | `1.5` | DOF ramp curve |
| `accent`, `default_accent` | `null`, `[20,60,80]` | Glow colour override / fallback |
| `image_ext`, `jpeg_quality` | `jpg`, `95` | `jpg` or `png`; quality for JPEG |

Any unknown field in a preset JSON raises an error instead of being silently ignored.

---

## What changed from prism-wallpapers

The old `prism-wallpapers` repo and its generated URLs were left untouched. For the full history see the original scripts; the important fixes in Facet are:

- **T2 no longer renders a blank grid** once unique titles run out. The old fallback passed the already-exhausted list as its own cycle pool; Facet uses separate shared-placement pools that fall back to cycling through the available titles, so every slot is filled even with only a handful of titles.
- **T1 with one landscape image** no longer raises `ZeroDivisionError`; the remaining tiles repeat the single image instead of leaving blank canvas.
- **Adult / low-engagement filter is wired in.** `is_blocked()` now runs on every TMDb discovery page, curated list and MDBList item (it was defined but never called before), with expanded NSFW text rules, high-signal TMDb keyword IDs (`without_keywords` on discover plus per-item keyword lookups elsewhere) and broad-tag exclusions so ordinary romance/drama is not caught.
- **Two-lane periodic rotation with compact history:** `facet periodic` supports independent `fast` (curated + networks, ≤14-day coverage) and `monthly` (companies + genres + providers, ≤30-day coverage) lanes, selected via `--lane` or both in the daily workflow, with one cursor per lane in `periodic-state.json`; a monthly compaction workflow keeps the `media` branch at a single snapshot commit while preserving every tracked file.
- **Provider and genre lookups** compare integer IDs correctly; previously `provider_id` / genre `id` (ints) were compared to string CLI args and always fell through to `unknown`.
- **`--output` is respected** for all modes; curated/MDBList/Letterboxd folder naming uses resolved IDs/labels instead of raw argument strings.
- **Flat presets keep the legacy tilt and pan.** `t1_flat` and `t2_flat` disable perspective (`pov_x/y = 0`, `warp_strength = 0`) but retain the original flat look (`tilt_deg: -10`, offsets `170/-80` for T1 and `335/100` for T2) instead of rendering a level grid.
- **Fanart responses are cached** alongside TMDb responses, so repeat renders don't re-hit Fanart for every title.
- **Config cleanup:** duplicate/dead knobs (`PERSPECTIVE_V`, `PERSPECTIVE_H`, `PRIORITY_ZONE`, duplicate `show_grad`, unused `file_4k` / `file_1080p`) were removed in favour of the single preset schema above.
- **One renderer:** the four near-duplicate scripts became one layout/render pipeline plus JSON presets; the repeated tile pools and perspective code can no longer drift apart.
- **Local Studio:** `facet studio` adds a local-only browser workbench over the same renderer, with live previews, all TMDb source types, Letterboxd/MDBList import, saved looks and final 1080p/4K renders. API keys never reach the browser. The static site's **Studio** tab (`site/studio.html`) shows the workbench, Logo cards mode and the local setup path without pretending the editor is hosted.
- **Logo card workbench:** a second Studio mode turns brand logos into cards using the legacy `logo_cards.py` background engines (linear, radial, dual, solid, transparent), now with square and portrait canvases, free logo placement (drag, arrow keys or numeric nudge/scale/margin/opacity), uploads, saved card looks and 1080p/4K PNG or JPG renders. The legacy background-string grammar is preserved for publishing compatibility; legacy per-logo placement tweaks are offered as an optional one-click action rather than applied silently.
- **Person sources read combined credits:** TMDb `/discover` ignores `with_people` for TV, which could surface unrelated popular shows. Person sources now read `/person/{id}/combined_credits` (cast and crew), filtered to films, series or both.
- **Letterboxd lists:** `facet render --url` and Studio accept public Letterboxd list URLs alongside MDBList. Facet parses the list's `posteritem` blocks (both legacy `<li>` and current inner-div data attributes), paginates, matches entries to TMDb by title + year, falls back to the film page's embedded TMDb ID when needed, keeps list order, handles 404/403/challenge responses with clear messages, retries transient blocks and keeps earlier pages if a later page fails. Letterboxd lists need only `TMDB_API_KEY`.
- **Directors and curated director walls:** the `director` source type (CLI, Studio and catalog type) pools films directed by a person from TMDb `movie_credits`, unlike the mixed-credit `person` source. [`directors.json`](directors.json) lists the 20 curated directors, and `facet directors` resolves names to TMDb people and renders 4 presets × 2 resolutions into `collections/directors/<person-id>-<slug>/`, outside the periodic rotation (`periodic` discovery skips `directors/`, and `director`/`letterboxd` remain invalid periodic source types). Sparse filmographies (24 or fewer directed titles) automatically render with the big landscape-poster presets (`t1_big`, `t1_big_flat`, `t2_big`, `t2_big_flat`) under the same canonical output stems, while denser filmographies keep the standard `t1`/`t2` walls.
- **Perspective fills to the vanishing point:** `warp_strength` is normalized so `1.0` is the full keystone, and the layout renders as many extra posters as the perspective preimage needs, so strong perspective no longer runs into black corners or folds.
- **Brand refresh:** the new orange `F` over a guide-grid mark and a bold sans wordmark replace the old outlined mark and serif wordmark across the Studio, site and favicons.
- **Media under PRSM Studio:** the published collections moved from `bramst0ne/prism-wallpapers` to the `media` branch of `prsmstudio/facet` (served at `cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections`), with the legacy repo untouched. The scheduled **Periodic backdrops** workflow renders rotating batches with `facet periodic`, publishes them to `media`, and refreshes the catalog and gallery.
- **Cache-busted gallery assets:** every catalog URL carries a short content hash (`?v=…`: git blob ID for clean tracked media, SHA-256 fallback for untracked/dirty files) so regenerated backdrops get a fresh browser URL, while the periodic workflow purges each changed jsDelivr path after pushing `media` so the CDN and catalog update together; untouched files keep their URL and stay cached. The tab icon uses the grid-`F` logo on a dark tile with cache-busting SVG/ICO/Apple-touch-icon links, link previews use a refreshed `site/og-card.jpg` Open Graph/Twitter card, and the README preview screenshots are recaptured from the live gallery.

---

## Roadmap

- [x] **Phase 1 — Core consolidation + fixes:** `facet` package, presets, CLI, bug fixes above, tests.
- [x] **Phase 2 — Catalog + static gallery:** `catalog.json`, configurable CDN base URL, `site/` gallery with search, filters, lightbox and copyable direct links.
- [x] **Phase 3 - Local Studio UI:** `facet studio` (FastAPI + local browser UI) with live optical tuning, all TMDb source types, MDBList, saved recipes and one-click 1080p/4K renders.
- [x] **Letterboxd lists and directors:** public Letterboxd list imports in CLI and Studio, a `director` source type, [`directors.json`](directors.json), `facet directors`, and 20 curated director collections in the gallery outside the periodic rotation.
- [x] **Logo card workbench:** Logo cards mode with brand library and uploads, every background and placement control, landscape/square/portrait aspects, drag/eyeball positioning, saved card looks and 1080p/4K renders.
- [x] **Media branch + periodic generations:** media published from `prsmstudio/facet@media`, catalog and CDN URLs updated, `facet periodic` rotation and the scheduled **Periodic backdrops** workflow.
- [ ] **Phase 4 - Hosted studio (optional):** WebGL preview, hosted CDN offload.

---

## Credits

Built by **PRSM Studio**. Metadata and artwork come from [TMDb](https://www.themoviedb.org/), with optional artwork from [Fanart.tv](https://www.fanart.tv/) and lists from [MDBList](https://mdblist.com/) and public [Letterboxd](https://letterboxd.com/) lists. This product uses the TMDb API but is not endorsed or certified by TMDb, and is not affiliated with Letterboxd or MDBList. All posters, backdrops, logos and card artwork belong to their respective studios, networks and rights holders. Code is released under the [MIT License](LICENSE).
