# Facet — project handoff (2026-12-30)

> **Update after handoff:** the pending work below was completed and pushed from the Windows checkout:
> `media` is at the director commit `1b88afb`, the catalog was rebuilt (139 / 1112 / 294 / 870), tests pass (142), and `main` contains all feature work plus this handoff. The sections below are kept as the project overview and pickup guide; the Linux session can simply `git pull` and verify the live deployment.

This file is the quick-start brief for continuing Facet in a new OpenCode session on Linux.
It covers both **what the project is** and **exactly where the work stopped**.

---

## 1. What Facet is

**Facet** (by PRSM Studio) is a cinematic TMDb wallpaper-collage generator plus a static gallery.

- **Published media:** a separate orphan `media` branch on `prsmstudio/facet` holds `collections/` (1,112 backdrops, 294 logos, 870 logo cards, ~1.1 GB). jsDelivr serves it at:
  `https://cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections/`
- **Main branch:** small — Python package, JSON presets, tests, catalog generator, static gallery and local Studio.
- **Static gallery:** `site/` reads `site/catalog.json`; deployed by GitHub Pages at
  `https://prsmstudio.github.io/facet/` and `https://prsmstudio.github.io/facet/studio.html`.
- **Local Studio:** `facet studio` starts a FastAPI workbench on `127.0.0.1:8787` for live previews, TMDb sources, Letterboxd/MDBList lists, saved looks and final 1080p/4K renders.
- **Periodic lanes:** daily GitHub Actions (`03:17 UTC`) refresh `fast` (4 curated charts + 34 networks, batch 4, ≤14 days) and `monthly` (36 companies → 22 genres → 23 providers, batch 4, ≤30 days). Directors, Letterboxd and MDBList are deliberately outside this rotation.
- **Safety:** `facet/filtering.py` rejects porn-industry and sex-central explicit titles using text rules, high-signal TMDb keyword IDs and broad-tag exclusions that preserve ordinary romance/drama.
- **Legacy:** `bramst0ne/prism-wallpapers` is untouched and must never be modified.

### Shipped shape

| Area | Count |
| --- | --- |
| Collections | 139 |
| Backdrops | 1,112 |
| Logos | 294 |
| Logo cards | 870 |
| Backdrop categories | networks 34, providers 23, companies 36, genres 22, curated 4, directors 20 |
| Backdrop presets per item | `t1`, `t1_flat`, `t2`, `t2_flat` × `1080p`/`4k` = 8 files |

Catalog URLs carry `?v=<hash>`: git blob ID for clean tracked media, SHA-256 fallback for dirty/untracked files. The media branch is about 1.1 GB.

---

## 2. Current state at handoff

### Repo

- Main repo was on `main` at `9c11f83` (`Refresh catalog after periodic backdrops` — 2026-12-30 daily run), fast-forwarded locally from `99b0647`.
- `origin/media` is at `fdd826d` (`Periodic backdrops: 2026-12-30`).
- Local `.media/` worktree was fast-forwarded to `fdd826d`.
- Media worktree path on Windows: `F:\Videos\MOVIES & TV\.scripts\facet\.media`; use `<repo>/.media` on Linux. It is git-ignored from `main`.

### Work in progress

**Main working tree changes are uncommitted.** They contain all the new features below (18 modified tracked files + new files):

- New: `directors.json`, `facet/directors.py`, `facet/sources/letterboxd.py`, `tests/test_directors.py`, `presets/t1_big.json`, `presets/t1_big_flat.json`, `presets/t2_big.json`, `presets/t2_big_flat.json`.
- Modified: `README.md`, `facet/catalog.py`, `facet/cli.py`, `facet/filtering.py`, `facet/periodic.py`, `facet/pipeline.py`, `facet/sources/__init__.py`, `facet/sources/tmdb.py`, `facet/studio/app.py`, `facet/studio/assets/index.html`, `facet/studio/assets/studio.js`, `facet/studio/sources.py`, `site/app.js`, `site/index.html`, `site/studio.html`, `tests/test_facet.py`, `tests/test_periodic.py`, `tests/test_studio.py`.
- Also new/uncommitted: this `HANDOFF.md`.

**Important if you are switching to a different machine/clone:** a fresh Linux clone from `origin/main` does **not** contain these uncommitted feature edits. Commit and push from the Windows checkout (or copy/patch the working tree) before relying on a separate Linux clone.

### Director assets commit status

- The background commit **completed**: `.media` now has commit `1b88afb` (`Add curated director backdrops with big sparse look`) on top of `fdd826d`, with all 160 director JPGs tracked. It had **not yet been pushed** at handoff time.
- Verify with `git -C .media status --short` (should be clean) and `git -C .media log --oneline -3`. If the commit is missing for any reason, run the commit command in section 4.1.

The director files are rendered and present in `.media/collections/directors/` (20 dirs, 160 JPGs, all Pillow-verified).

### Validation already done

- Full Python suite passed on Windows: **142 tests**, `OK` (`python -m unittest discover -s tests -t .`, ~13 s).
- `node --check` passed for `site/app.js`, `site/studio.js`, `facet/studio/assets/studio.js`.
- `git diff --check` clean.
- Real Letterboxd CLI smoke test passed (`facet render --url https://letterboxd.com/potherca/list/the-awesome-sci-fi-list/ ...` → `collections/letterboxd/the-awesome-sci-fi-list/backdrops/t1_1080p.jpg`); missing list returns the clean 404 message.
- All 20 director directories have 8 valid backdrops each at 1920×1080 / 3840×2160. Sparse directors were re-rendered with the new big look; dense directors still use the standard look.

---

## 3. What was built in this batch

### Letterboxd list import (CLI + Studio)

- Public list URLs `https://letterboxd.com/<user>/list/<slug>/` (and `/page/N/`) plus shorthand `<user>/list/<slug>`.
- Parses both current inner-div and legacy `<li>` `posteritem` blocks (`data-item-name`, `data-item-slug`), preserves list order (ignores `--sort`).
- TMDb resolution: `/search/movie` title+year, then no-year, then film-page `data-tmdb-id` fallback.
- Label from slug (`the_awesome_sci_fi_list`); output `collections/letterboxd/<label>/backdrops`.
- Category/type `letterboxd`; artwork check, `is_blocked`, keyword fetch/rejection.
- Errors: 404 missing/private/deleted, 403 blocked, browser-challenge detection; browser-like UA; one retry for transient 403/429/5xx/challenge; later page failure keeps earlier pages with warning; per-entry resolution exceptions skip only that entry.
- Needs only `TMDB_API_KEY` (no extra key). MDBList remains on `MDBLIST_API_KEY`.

### Director source + curated directors

- `director` source type (CLI `--type director`, Studio source, catalog type): TMDb `/person/{id}/movie_credits`, crew with `job == "Director"`, keyword-enriched/filtered, popularity-sorted.
- `directors.json`: 20 curated names — Alfred Hitchcock, Brian De Palma, Christopher Nolan, David Fincher, David Lynch, Denis Villeneuve, Francis Ford Coppola, Greta Gerwig, Guillermo del Toro, James Cameron, John Carpenter, Martin Scorsese, Paul Thomas Anderson, Peter Jackson, Quentin Tarantino, Ridley Scott, Spike Lee, Stanley Kubrick, Steven Spielberg, Wes Anderson.
- `facet directors` CLI resolves names via `/search/person` (Directing first, actor-directors still selectable) and renders `collections/directors/<person-id>-<slug>/backdrops`.
- Studio source search ranks Directing department first; Studio URL inputs are generic (`info.input == "url"` / `isUrlSource()`).
- Added Studio sample chip: `{"type": "director", "ids": ["525"], "name": "Christopher Nolan", "note": "Director · 525"}` (sample count now 8).
- Directors are excluded from periodic discovery and invalid as `periodic.json` source types.

### Sparse-director “big landscape” look (latest request)

Some directors have only a handful of films (Greta Gerwig: 5; PTA/Kubrick: 14; Fincher/Cameron/del Toro/Tarantino: 15; Nolan/Peter Jackson: 16; Villeneuve: 18; Wes Anderson: 22; Carpenter: 24). Standard walls repeated tiny posters heavily.

- Added presets:
  - `t1_big` (`layout t1`, canonical `output_stem: t1`): landscape_w 760, priority_cutoff 0.6, same perspective camera as `t1`.
  - `t1_big_flat` (`output_stem: t1_flat`): landscape_w 760, priority_cutoff 0.6, legacy flat tilt/pan preserved.
  - `t2_big` (`layout t2`, `output_stem: t2`): landscape_w 700 / portrait_w 460, priority_cutoff 0.6, same perspective camera as `t2`.
  - `t2_big_flat` (`output_stem: t2_flat`): landscape_w 700 / portrait_w 460, priority_cutoff 0.6, legacy flat tilt/pan preserved.
- `facet/directors.py` auto-selects the `*_big` preset for each base preset when a director has **24 or fewer** directed titles (`SPARSE_DIRECTOR_MAX_TITLES = 24`). Output stems stay canonical, so the catalog/site still sees normal `t1`/`t1_flat`/`t2`/`t2_flat` variants. Dense filmographies keep standard presets. A title-count failure falls back to the standard look. Explicit custom preset names pass through unchanged.
- `facet directors --preset t1_big` etc. can force the sparse look for any director.

### Gallery / docs / tests touched

- `site/app.js`: category colors for `directors` and `letterboxd`; lightbox metadata labels no-TMDb items as “Curated collection”, “MDBList collection” or “Letterboxd list”.
- `site/index.html`: meta count 139; `site/studio.html`: Studio copy mentions Letterboxd/directors.
- README: Letterboxd + directors docs, preset table with big variants, counts 139/1112/294/870, scale 1.1 GB, 142 tests, changelog.
- Tests: 142 total, including `tests/test_directors.py`; expanded `test_studio.py` (8 samples, director/letterboxd types), `test_facet.py` (big presets geometry/stems), `test_periodic.py` (directors/letterboxd excluded).

---

## 4. Pending steps (in order)

### 4.1 Finish `.media` director commit/push

On Linux from repo root:

```bash
# 1. Check state (directors commit 1b88afb should already exist and tree should be clean)
git -C .media status --short
git -C .media log --oneline -4

# 2. Only if collections/directors is somehow still untracked/uncommitted:
git -C .media add collections/directors
git -C .media commit -m "Add curated director backdrops with big sparse look"

# 3. Refresh remote state before pushing (daily periodic workflow may have added a commit)
git -C .media fetch --no-tags origin media
git -C .media log --oneline --decorate -4 origin/media

# If origin/media moved ahead, replay your commit on top without force-push:
git -C .media rebase origin/media
# (or `git -C .media merge --no-edit origin/media` if you prefer a merge commit)

git -C .media push origin media
```

Expected media commit contains `collections/directors/` (20 dirs, 160 files). Never force-push or rewrite `media` locally; the compaction workflow owns history compaction.

### 4.2 Rebuild catalog on `main`

Only after the directors commit exists in git (so `--tracked-only` indexes them):

```bash
python -m facet.cli catalog \
  --collections .media/collections \
  --tracked-only \
  --out catalog.json \
  --site site
```

Verify catalog:
- `counts`: `items 139`, `backdrops 1112`, `logos 294`, `cards 870`.
- Every `assets.backdrops` block has `t1`, `t1_flat`, `t2`, `t2_flat` × `4k`/`1080p`.
- Existing 119 non-director items keep their previous catalog URLs; director URLs point at `collections/directors/<id>-<slug>/backdrops/...` with `?v=<hash>`.

### 4.3 Run checks again after catalog rebuild

```bash
python -m unittest discover -s tests -t .
node --check site/app.js
node --check site/studio.js
node --check facet/studio/assets/studio.js
git diff --check
```

Expect 142 tests OK.

### 4.4 Commit and push `main`

Stage only the feature/docs/catalog files listed in section 2 (plus `HANDOFF.md` if you want it tracked). Never stage `.env`, `recipes/`, `studio-output/`, caches, or temp files.

Suggested commit message: `Add Letterboxd lists, curated directors and big sparse look`

```bash
git push origin main
```

Wait for GitHub Pages deploy (`.github/workflows/pages.yml` runs on pushes touching `site/`; the daily periodic workflow also refreshes the catalog).

### 4.5 Verify live deployment

- Gallery: `https://prsmstudio.github.io/facet/` — Directors chip present, counts 139 collections / 1112 backdrops, catalog loads.
- Studio tab: `https://prsmstudio.github.io/facet/studio.html` — copy mentions Letterboxd + directors.
- Deep link test: `https://prsmstudio.github.io/facet/?v=t2_flat&r=1080p&c=directors#item/directors/525-christopher-nolan` should lightbox Christopher Nolan.
- jsDelivr test: fetch a director backdrop URL from catalog (e.g. `cdn.jsdelivr.net/gh/prsmstudio/facet@media/collections/directors/525-christopher-nolan/backdrops/t2_flat_4k.jpg?v=...`) and confirm HTTP 200.
- Spot-check sparse director big look (Greta Gerwig / Wes Anderson) and a dense director standard look (Hitchcock / Scorsese).

### 4.6 Recapture README previews (if time)

`docs/preview-hero.jpg`, `docs/preview-catalog.jpg`, `docs/preview-lightbox.jpg` still show the old 119-collection/952 state and old chip row. Recapture from the live site after deploy at viewport 1440×1000. Suggested lightbox deep link: `?v=t2_flat&r=1080p&c=directors#item/directors/...`. Commit refreshed images and push.

### 4.7 Optional: GitHub About metadata

GitHub API credential lacked repo admin (`PATCH` 404) and no `gh` was available. If desired, set manually in repo settings:
- Description: `Cinematic TMDb wallpaper collages by PRSM Studio — browse the published gallery with direct 1080p/4K links, or run the local Studio to tune looks and build brand logo cards.`
- Homepage: `https://prsmstudio.github.io/facet/`
- Topics: `tmdb`, `wallpapers`, `backdrops`, `media-center`, `media-server`, `python`, `fastapi`, `studio`, `logo-cards`, `github-pages`, `jsdelivr`

---

## 5. Linux pickup guide

Assumptions: Python 3.10+ (tested 3.12), git, optional Node for JS syntax checks. TMDb/Fanart/MDBList keys live in repo-root `.env` (never commit).

```bash
cd /path/to/facet
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m unittest discover -s tests -t .   # expect 142 OK

# .media worktree (if not already present)
git fetch --no-tags origin media
git worktree add .media media
git -C .media status --short
```

Useful commands:

```bash
# inspect pending state
git status --short
git -C .media log --oneline -3

# render curated directors (sparse auto-selects big presets)
python -m facet directors --dry-run
python -m facet directors --name "Greta Gerwig" --collections .media/collections
python -m facet directors --missing --collections .media/collections

# single look render / list presets
python -m facet presets
python -m facet render --id 525 --type director --preset t2_big --res 1080p --collections .media/collections

# rebuild catalog
python -m facet.cli catalog --collections .media/collections --tracked-only --out catalog.json --site site

# local site preview
python -m http.server 8765 --directory site

# local Studio
python -m facet studio --no-open --port 8787
```

OpenCode session starter prompt:

> Read `HANDOFF.md` and continue Facet from section 4. First check `git status` on main and `.media`; the media director commit `1b88afb` is local and still needs pushing. Push media, rebuild the catalog with `--tracked-only`, run the 142-test suite, then commit and push main. Report live Pages/jsDelivr verification and any remaining preview screenshot refresh.

---

## 6. Key decisions / constraints to preserve

- Do **not** modify `prism-wallpapers`; it is reference only.
- Keep `main` small; all media belongs on `media` under `collections/`.
- Never commit `.env`, `recipes/`, `studio-output/`, caches, temp/test artifacts.
- Periodic lanes stay unchanged: `fast` batch 4 ≤14 days; `monthly` batch 4 ≤30 days; daily cron `17 3 * * *`.
- Flat presets keep legacy tilt/pan: `tilt_deg: -10`, T1 offsets `170/-80`, T2 `335/100`, `pov_x/y: 0`, `warp_strength: 0`.
- Letterboxd imports need no API key beyond `TMDB_API_KEY`; MDBList keeps `MDBLIST_API_KEY`.
- Directors are curated, not periodic; `periodic.py` discovery must keep skipping `directors/`, `letterboxd/`, `mdblist/`.
- Sparse big presets must keep canonical output stems (`t1`/`t1_flat`/`t2`/`t2_flat`) so gallery variant selectors/catalog remain compatible.
- Site/catalog URLs are cache-busted with `?v=<hash>`; untracked/dirty files use SHA-256 fallback, so catalog rebuild must happen after media commit/push or hashes will differ.
- At handoff, `.media` commit `1b88afb` contains the 160 director JPGs on top of `fdd826d`; the only remaining media action is push (after fetch/rebase if the daily periodic workflow moved `origin/media`).

---

## 7. Relevant files

| Path | Role |
| --- | --- |
| `facet/directors.py` | Manifest loading, TMDb resolution, minimal director metadata |
| `facet/sources/letterboxd.py` | Letterboxd list parser, pagination, retries, TMDb resolution |
| `facet/sources/tmdb.py` | TMDb sources incl. `director`, person search | 
| `facet/pipeline.py` | `render_preset` dispatch, `url_list_source`, output folder naming |
| `facet/cli.py` | `facet render`, `facet directors`, `facet periodic`, `facet studio`, `facet catalog`, `facet presets` |
| `facet/catalog.py` | Catalog scan, category/type mapping, content-hash URLs |
| `facet/periodic.py` | Lane discovery/rotation, excludes directors/Letterboxd/MDBList |
| `facet/studio/sources.py` + `app.py` + `assets/studio.js` | Studio source specs, URLs, samples, search |
| `presets/*_big*.json` | Sparse-director big look presets |
| `directors.json` | 20 curated director names |
| `site/app.js`, `site/index.html`, `site/studio.html` | Gallery categories/lightbox/Studio showcase |
| `tests/test_directors.py` | Director manifest/render/CLI tests |
| `.media/collections/directors/` | 20 rendered director folders (160 files) |
| `catalog.json`, `site/catalog.json` | Generated catalog files (rebuild after `.media` push) |
| `docs/preview-*.jpg` | README screenshots (stale: old 119 collections; recapture after deploy) |
