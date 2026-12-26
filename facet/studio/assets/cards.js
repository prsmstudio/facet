/* Facet Studio — logo card workbench.
   Renders brand logo cards through the local FastAPI process only. */
(() => {
  "use strict";

  const STORAGE_KEY = "facet.studio.cards.v1";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ---------------------------------------------------------------------------
  // Helpers
  // ---------------------------------------------------------------------------

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const roundTo = (value, decimals) => {
    const f = 10 ** decimals;
    const rounded = Math.round((value + Number.EPSILON) * f) / f;
    return Object.is(rounded, -0) ? 0 : rounded;
  };
  const formatNum = (value, decimals = 2) => {
    const n = roundTo(Number(value) || 0, decimals);
    return String(Number(n.toFixed(decimals)));
  };
  const decimalsForStep = (step) => {
    const s = String(step);
    return s.includes(".") ? s.split(".")[1].length : 0;
  };
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const formatBytes = (bytes) => {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
    return `${(n / 1024 / 1024).toFixed(2)} MB`;
  };
  const folderName = (path) => {
    const parts = String(path || "").split(/[\\/]/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : "studio-output";
  };
  const sanitizeStem = (raw, fallback = "logo_card") => {
    const cleaned = String(raw || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 48);
    return cleaned || fallback;
  };
  const normalizeHex = (value, allowBare = true) => {
    let text = String(value ?? "").trim().replace(/^#/, "");
    if (!allowBare && !/^#/.test(String(value ?? "").trim())) return null;
    if (/^[0-9a-fA-F]{3}$/.test(text)) {
      text = text
        .split("")
        .map((ch) => ch + ch)
        .join("");
    }
    if (!/^[0-9a-fA-F]{6}$/.test(text)) return null;
    return "#" + text.toLowerCase();
  };

  function errorMessageFrom(data, fallback) {
    const detail = data && data.detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length) {
      return detail
        .map((row) => {
          const loc = Array.isArray(row.loc) ? row.loc[row.loc.length - 1] : "";
          return (loc ? `${loc}: ` : "") + (row.msg || "Invalid value");
        })
        .join("; ");
    }
    return fallback;
  }

  async function api(path, { method = "GET", body } = {}) {
    let res;
    try {
      res = await fetch(path, {
        method,
        headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch (_err) {
      throw new Error("Could not reach the local Studio server. Is facet studio still running?");
    }
    let data = null;
    try {
      data = await res.json();
    } catch (_err) {
      data = null;
    }
    if (!res.ok) {
      const error = new Error(errorMessageFrom(data, `Request failed (${res.status})`));
      error.status = res.status;
      throw error;
    }
    return data;
  }

  async function readError(res) {
    let data = null;
    try {
      data = await res.json();
    } catch (_err) {
      data = null;
    }
    return { status: res.status, message: errorMessageFrom(data, `Request failed (${res.status})`) };
  }

  const randomId = () =>
    window.crypto && typeof window.crypto.randomUUID === "function"
      ? window.crypto.randomUUID()
      : "c-" + Math.random().toString(36).slice(2) + Date.now().toString(36);

  // ---------------------------------------------------------------------------
  // Fallbacks + field definitions (mirror facet.cards.CardLook / CardLookModel)
  // ---------------------------------------------------------------------------

  const FALLBACK_ASPECTS = [
    { id: "landscape", label: "Landscape", ratio: "16:9", width: 1920, height: 1080 },
    { id: "square", label: "Square", ratio: "1:1", width: 1080, height: 1080 },
    { id: "portrait", label: "Portrait", ratio: "9:16", width: 1080, height: 1920 },
  ];

  const FALLBACK_DEFAULT_LOOK = {
    aspect: "landscape",
    bg_type: "linear",
    solid_color: "#151515",
    linear_from: "#151515",
    linear_to: "#282828",
    linear_angle: 45,
    radial_core: "#24242c",
    radial_outer: "#0f0f13",
    radial_cx: 0.35,
    radial_cy: 0.35,
    dual_core1: "#2d1d2d",
    dual_core2: "#231a3a",
    dual_outer: "#0e0914",
    dual_cx1: 0.3,
    dual_cy1: 0.5,
    dual_cx2: 0.7,
    dual_cy2: 0.5,
    margin: 240,
    scale: 1,
    offset_x: 0,
    offset_y: 0,
    crop: true,
    opacity: 1,
    format: "png",
    jpeg_quality: 95,
    stem: "logo_card",
  };

  const HEX_KEYS = [
    "solid_color",
    "linear_from",
    "linear_to",
    "radial_core",
    "radial_outer",
    "dual_core1",
    "dual_core2",
    "dual_outer",
  ];

  const BG_FIELDS = [
    "bg_type",
    "solid_color",
    "linear_from",
    "linear_to",
    "linear_angle",
    "radial_core",
    "radial_outer",
    "radial_cx",
    "radial_cy",
    "dual_core1",
    "dual_core2",
    "dual_outer",
    "dual_cx1",
    "dual_cy1",
    "dual_cx2",
    "dual_cy2",
  ];

  const BG_TYPES = ["transparent", "solid", "linear", "radial", "dual"];
  const ASPECT_IDS = ["landscape", "square", "portrait"];

  const NUMERIC_SPECS = {
    // Background
    linear_angle: { label: "Angle", min: -180, max: 180, step: 1, unit: "°" },
    radial_cx: { label: "Horizontal", min: 0, max: 1, step: 0.01, hint: "0 = left edge · 1 = right edge." },
    radial_cy: { label: "Vertical", min: 0, max: 1, step: 0.01, hint: "0 = top edge · 1 = bottom edge." },
    dual_cx1: { label: "Horizontal", min: 0, max: 1, step: 0.01 },
    dual_cy1: { label: "Vertical", min: 0, max: 1, step: 0.01, hint: "0 = left / top · 1 = right / bottom." },
    dual_cx2: { label: "Horizontal", min: 0, max: 1, step: 0.01 },
    dual_cy2: { label: "Vertical", min: 0, max: 1, step: 0.01 },
    // Placement
    offset_x: { label: "Horizontal nudge", min: -960, max: 960, step: 1, unit: "px" },
    offset_y: { label: "Vertical nudge", min: -960, max: 960, step: 1, unit: "px" },
    scale: { label: "Logo scale", min: 0.1, max: 3, step: 0.01, unit: "×" },
    margin: { label: "Safe margin", min: 0, max: 480, step: 5, unit: "px" },
    opacity: { label: "Opacity", min: 0, max: 1, step: 0.01 },
    // Output
    jpeg_quality: { label: "JPG quality", min: 60, max: 100, step: 1 },
  };

  const PLACEMENT_KEYS = ["offset_x", "offset_y", "scale", "margin", "opacity"];
  const BG_NUMERIC_KEYS = ["linear_angle", "radial_cx", "radial_cy", "dual_cx1", "dual_cy1", "dual_cx2", "dual_cy2"];
  const MAX_OFFSET = 960;

  // ---------------------------------------------------------------------------
  // State
  // ---------------------------------------------------------------------------

  const state = {
    meta: null,
    look: null,
    logo: null,
    uploads: [],
    recipes: [],
    activeRecipeId: null,
    resolution: "1080p",
    guides: true,
    libraryOpen: null,
    category: "all",
    search: "",
    mode: "backdrops",
    clientId: "card",
    previewSeq: 0,
    previewController: null,
    previewUrl: null,
    previewAspect: null,
    previewMs: null,
    hasPreview: false,
    loading: false,
    previewError: null,
    bounds: null,
    boundsOffsetX: 0,
    boundsOffsetY: 0,
    rendering: false,
    uploadBusy: false,
    ready: false,
  };

  const el = {};
  let toastTimer = null;
  let previewTimer = null;
  let drag = null;
  let frameFitQueued = false;

  function refs() {
    const ids = [
      "studio-shell", "mode-switch", "backdrops-workbench", "card-workbench", "toast",
      "card-reset-look", "card-save-look",
      "card-logo-current", "card-logo-current-img", "card-logo-current-name", "card-logo-current-meta",
      "card-upload-input", "card-upload-btn", "card-upload-note", "card-logo-search",
      "card-logo-category", "card-logo-list", "card-library-status", "card-look-grid",
      "card-saved-count", "card-recipe-list",
      "card-stage", "card-stage-kicker", "card-stage-title", "card-center-btn", "card-guides-toggle",
      "card-stage-viewport", "card-frame", "card-checker", "card-preview-img", "card-guides",
      "card-margin-box", "card-center-mark", "card-logo-box", "card-frame-loading",
      "card-frame-loading-text", "card-empty-state", "card-status-dot", "card-status-text", "card-stage-stats",
      "card-controls-scroll", "card-aspect-picker", "card-aspect-hint", "card-bg-picker",
      "card-bg-controls", "card-bg-spec", "card-placement-controls", "card-crop",
      "card-hotfix-row", "card-hotfix-note", "card-apply-hotfix", "card-reset-placement",
      "card-resolution-picker", "card-format-picker", "card-format-hint", "card-output-extra",
      "card-stem", "card-stem-suffix", "card-copy-recipe", "card-copy-bgspec",
      "card-render-progress", "card-render-stage", "card-render-percent", "card-render-bar",
      "card-render-button", "card-render-dims", "card-output-note",
      "card-save-dialog", "card-save-form", "card-look-name", "card-save-error",
      "card-save-cancel", "card-save-confirm", "card-result-dialog", "card-result-img",
      "card-result-meta", "card-result-path", "card-result-open", "card-result-download", "card-result-close",
    ];
    ids.forEach((id) => (el[id] = document.getElementById(id)));
  }

  function toast(message, isError = false) {
    if (!el.toast) return;
    el.toast.textContent = message;
    el.toast.classList.toggle("is-error", Boolean(isError));
    el.toast.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.remove("is-visible"), isError ? 4200 : 2600);
  }

  // ---------------------------------------------------------------------------
  // Aspect + look helpers
  // ---------------------------------------------------------------------------

  function aspectMeta(aspectId) {
    const list = (state.meta && state.meta.aspects) || FALLBACK_ASPECTS;
    return list.find((row) => row.id === aspectId) || list[0] || FALLBACK_ASPECTS[0];
  }

  function logicalSize(aspectId) {
    const meta = aspectMeta(aspectId);
    return [Number(meta.width) || 1920, Number(meta.height) || 1080];
  }

  function aspectLabel(aspectId) {
    return aspectMeta(aspectId).label || "Landscape";
  }

  function normalizeFormat(value) {
    const text = String(value || "").trim().toLowerCase().replace(/^\./, "");
    return text === "jpg" || text === "jpeg" ? "jpg" : "png";
  }

  function defaultLookData() {
    const defaults = state.meta && state.meta.default_look;
    return defaults && typeof defaults === "object" ? defaults : FALLBACK_DEFAULT_LOOK;
  }

  function coerceLook(raw, defaults) {
    const base = clone(defaults || FALLBACK_DEFAULT_LOOK);
    const src = raw && typeof raw === "object" ? raw : {};
    const look = { ...base, ...src };
    if (!ASPECT_IDS.includes(look.aspect)) look.aspect = "landscape";
    if (!BG_TYPES.includes(look.bg_type)) look.bg_type = "linear";
    look.format = normalizeFormat(look.format);
    if (look.bg_type === "transparent") look.format = "png";
    HEX_KEYS.forEach((key) => {
      look[key] = normalizeHex(look[key], true) || normalizeHex(base[key], true) || "#000000";
    });
    Object.entries(NUMERIC_SPECS).forEach(([key, spec]) => {
      const decimals = decimalsForStep(spec.step);
      const rawValue = Number(look[key]);
      const fallback = Number(base[key]);
      const value = Number.isFinite(rawValue) ? rawValue : Number.isFinite(fallback) ? fallback : spec.min;
      look[key] = clamp(roundTo(value, decimals), spec.min, spec.max);
    });
    look.margin = Math.round(look.margin);
    look.offset_x = Math.round(look.offset_x);
    look.offset_y = Math.round(look.offset_y);
    look.jpeg_quality = Math.round(look.jpeg_quality);
    look.crop = look.crop !== false;
    look.stem = sanitizeStem(look.stem || base.stem || "logo_card");
    return look;
  }

  function lookPayload() {
    const l = state.look;
    return {
      aspect: l.aspect,
      bg_type: l.bg_type,
      solid_color: l.solid_color,
      linear_from: l.linear_from,
      linear_to: l.linear_to,
      linear_angle: roundTo(Number(l.linear_angle), 2),
      radial_core: l.radial_core,
      radial_outer: l.radial_outer,
      radial_cx: roundTo(Number(l.radial_cx), 4),
      radial_cy: roundTo(Number(l.radial_cy), 4),
      dual_core1: l.dual_core1,
      dual_core2: l.dual_core2,
      dual_outer: l.dual_outer,
      dual_cx1: roundTo(Number(l.dual_cx1), 4),
      dual_cy1: roundTo(Number(l.dual_cy1), 4),
      dual_cx2: roundTo(Number(l.dual_cx2), 4),
      dual_cy2: roundTo(Number(l.dual_cy2), 4),
      margin: Math.round(Number(l.margin)),
      scale: roundTo(Number(l.scale), 2),
      offset_x: Math.round(Number(l.offset_x)),
      offset_y: Math.round(Number(l.offset_y)),
      crop: Boolean(l.crop),
      opacity: roundTo(Number(l.opacity), 2),
      format: l.format,
      jpeg_quality: Math.round(Number(l.jpeg_quality)),
      stem: l.stem,
    };
  }

  function bgSpec(look) {
    const bare = (hex) => String(hex || "").replace(/^#/, "").toLowerCase();
    const num = (value) => {
      const rounded = roundTo(Number(value) || 0, 4);
      return String(Number(rounded.toFixed(4)));
    };
    switch (look.bg_type) {
      case "transparent":
        return "transparent";
      case "solid":
        return bare(look.solid_color);
      case "linear":
        return `linear:${bare(look.linear_from)}:${bare(look.linear_to)}:${num(look.linear_angle)}`;
      case "radial":
        return `radial:${bare(look.radial_core)}:${bare(look.radial_outer)}:${num(look.radial_cx)}:${num(look.radial_cy)}`;
      case "dual":
        return (
          `dual:${bare(look.dual_core1)}:${bare(look.dual_core2)}:${bare(look.dual_outer)}:` +
          `${num(look.dual_cx1)}:${num(look.dual_cy1)}:${num(look.dual_cx2)}:${num(look.dual_cy2)}`
        );
      default:
        return "";
    }
  }

  function sameHex(a, b) {
    return String(a || "").toLowerCase() === String(b || "").toLowerCase();
  }

  function near(a, b) {
    return Math.abs(Number(a) - Number(b)) < 0.005;
  }

  function bgMatches(a, b) {
    if (!a || !b || a.bg_type !== b.bg_type) return false;
    switch (a.bg_type) {
      case "transparent":
        return true;
      case "solid":
        return sameHex(a.solid_color, b.solid_color);
      case "linear":
        return (
          sameHex(a.linear_from, b.linear_from) &&
          sameHex(a.linear_to, b.linear_to) &&
          Math.abs(Number(a.linear_angle) - Number(b.linear_angle)) < 0.05
        );
      case "radial":
        return (
          sameHex(a.radial_core, b.radial_core) &&
          sameHex(a.radial_outer, b.radial_outer) &&
          near(a.radial_cx, b.radial_cx) &&
          near(a.radial_cy, b.radial_cy)
        );
      case "dual":
        return (
          sameHex(a.dual_core1, b.dual_core1) &&
          sameHex(a.dual_core2, b.dual_core2) &&
          sameHex(a.dual_outer, b.dual_outer) &&
          near(a.dual_cx1, b.dual_cx1) &&
          near(a.dual_cy1, b.dual_cy1) &&
          near(a.dual_cx2, b.dual_cx2) &&
          near(a.dual_cy2, b.dual_cy2)
        );
      default:
        return false;
    }
  }

  // ---------------------------------------------------------------------------
  // Persistence
  // ---------------------------------------------------------------------------

  function persist() {
    if (!state.ready) return;
    try {
      const logo = state.logo
        ? state.logo.kind === "upload"
          ? {
              kind: "upload",
              token: state.logo.token,
              name: state.logo.name,
              url: state.logo.url,
              width: state.logo.width,
              height: state.logo.height,
              stem: state.logo.stem,
            }
          : { kind: "ref", ref: state.logo.ref, brandId: state.logo.brandId }
        : null;
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          v: 1,
          look: lookPayload(),
          logo,
          ui: {
            resolution: state.resolution,
            guides: state.guides,
            activeRecipeId: state.activeRecipeId,
            libraryOpen: state.libraryOpen,
          },
        }),
      );
    } catch (_err) {
      /* storage can be unavailable in private mode — the editor still works */
    }
  }

  function readSavedState() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch (_err) {
      return null;
    }
  }

  // @@PART2@@

  // ---------------------------------------------------------------------------
  // Logo identity helpers
  // ---------------------------------------------------------------------------

  function logoRefUrl(ref) {
    return "/api/cards/logo/" + String(ref || "").split("/").map(encodeURIComponent).join("/");
  }

  function fileTitle(name) {
    return String(name || "logo").replace(/\.[a-z0-9]+$/i, "") || "logo";
  }

  function makeRefLogo(brand, entry) {
    return {
      kind: "ref",
      ref: entry.ref,
      brandId: brand.id,
      category: brand.category,
      categoryLabel: brand.category_label,
      title: brand.name,
      slug: `${brand.category}-${brand.slug}`,
      label: entry.label,
      variant: entry.variant,
      variantLabel: entry.variant_label,
      stem: entry.stem,
      fileName: entry.file,
      hotfix: entry.hotfix || null,
      url: logoRefUrl(entry.ref),
    };
  }

  function makeUploadLogo(entry) {
    return {
      kind: "upload",
      token: entry.token,
      title: fileTitle(entry.name),
      name: entry.name,
      slug: "uploads",
      label: "Uploaded",
      stem: entry.stem,
      width: entry.width,
      height: entry.height,
      url: entry.url || `/api/cards/uploads/${encodeURIComponent(entry.token)}`,
    };
  }

  function isSelectedRef(ref) {
    return Boolean(state.logo && state.logo.kind === "ref" && state.logo.ref === ref);
  }

  function isSelectedUpload(token) {
    return Boolean(state.logo && state.logo.kind === "upload" && state.logo.token === token);
  }

  function autoStemFor(logo) {
    return sanitizeStem("card_" + String((logo && logo.stem) || "logo").toLowerCase());
  }

  // ---------------------------------------------------------------------------
  // Logo library (left rail)
  // ---------------------------------------------------------------------------

  function visibleBrands() {
    const brands = (state.meta && state.meta.brands) || [];
    const q = state.search.trim().toLowerCase();
    return brands.filter((brand) => {
      if (state.category !== "all" && brand.category !== state.category) return false;
      if (!q) return true;
      const hay = [brand.name, brand.slug, String(brand.tmdb_id || "")].join(" ").toLowerCase();
      return q.split(/\s+/).every((token) => hay.includes(token));
    });
  }

  function uploadTileHtml(entry) {
    const active = isSelectedUpload(entry.token);
    return `<button type="button" class="logo-tile${active ? " is-active" : ""}" data-logo-kind="upload" data-token="${esc(entry.token)}" data-variant="upload" title="${esc(entry.name)}" aria-label="Uploaded logo ${esc(entry.name)}" aria-pressed="${active ? "true" : "false"}">
      <span class="logo-tile-img"><img src="${esc(entry.url)}" alt="" loading="lazy" draggable="false"></span>
      <span class="logo-tile-label">${esc(entry.name)}</span>
    </button>`;
  }

  function uploadsHtml() {
    if (!state.uploads.length) return "";
    return `<div class="logo-uploads"><span class="logo-uploads-title">Your uploads</span><div class="logo-brand-body">${state.uploads
      .map(uploadTileHtml)
      .join("")}</div></div>`;
  }

  function brandBodyHtml(brand) {
    return brand.logos
      .map((logo) => {
        const active = isSelectedRef(logo.ref);
        const tip = `${brand.name} · ${logo.label}${logo.hotfix ? " · legacy placement tweak available" : ""}`;
        return `<button type="button" class="logo-tile${active ? " is-active" : ""}" data-logo-kind="ref" data-brand-id="${esc(brand.id)}" data-ref="${esc(logo.ref)}" data-variant="${esc(logo.variant)}" title="${esc(tip)}" aria-label="${esc(brand.name)} ${esc(logo.label)}" aria-pressed="${active ? "true" : "false"}">
        <span class="logo-tile-img"><img src="${esc(logoRefUrl(logo.ref))}" alt="" loading="lazy" draggable="false"></span>
        <span class="logo-tile-label">${logo.hotfix ? '<i class="logo-tile-hotfix" aria-hidden="true"></i>' : ""}${esc(logo.label)}</span>
      </button>`;
      })
      .join("");
  }

  function brandHtml(brand, open) {
    return `<div class="logo-brand${open ? " is-open" : ""}" data-brand="${esc(brand.id)}" data-category="${esc(brand.category)}">
      <button type="button" class="logo-brand-head" data-action="toggle-brand" aria-expanded="${open ? "true" : "false"}">
        <span class="logo-brand-dot" aria-hidden="true"></span>
        <span class="logo-brand-name">${esc(brand.name)}</span>
        <span class="logo-brand-count">${brand.logos.length}</span>
        <svg class="icon icon-sm logo-brand-chevron" aria-hidden="true"><use href="#i-chevron"></use></svg>
      </button>
      ${open ? `<div class="logo-brand-body">${brandBodyHtml(brand)}</div>` : ""}
    </div>`;
  }

  function updateLibraryStatus() {
    const node = el["card-library-status"];
    if (!node) return;
    if (state.meta && state.meta.available) {
      node.hidden = true;
      node.textContent = "";
      return;
    }
    node.hidden = false;
    const dir = state.meta && state.meta.collections_dir;
    node.innerHTML = dir
      ? `No brand logos found at <code>${esc(dir)}</code>. Point <code>FACET_COLLECTIONS_DIR</code> at a collections folder, or upload a logo above.`
      : "No brand logo library is available — upload a logo above to start.";
  }

  function renderLibrary() {
    if (!el["card-logo-list"]) return;
    const brands = visibleBrands();
    let html = uploadsHtml();
    if (!brands.length) {
      const hasAny = Boolean(state.meta && state.meta.brands && state.meta.brands.length);
      const message = hasAny && state.search.trim()
        ? `No brand matches “${esc(state.search.trim())}”.`
        : "No brand logos in this category.";
      html += `<p class="logo-library-empty">${message}</p>`;
    } else {
      html += brands.map((brand) => brandHtml(brand, brand.id === state.libraryOpen)).join("");
    }
    el["card-logo-list"].innerHTML = html;
    updateLibraryStatus();
  }

  function filterLibrary() {
    const brands = visibleBrands();
    if (state.libraryOpen && !brands.some((brand) => brand.id === state.libraryOpen)) state.libraryOpen = null;
    if (!state.libraryOpen && brands.length) state.libraryOpen = brands[0].id;
    renderLibrary();
    persist();
  }

  function brandElement(brandId) {
    return $$(".logo-brand", el["card-logo-list"]).find((node) => node.dataset.brand === brandId) || null;
  }

  function toggleBrand(brandId) {
    const brand = visibleBrands().find((row) => row.id === brandId);
    const node = brandElement(brandId);
    if (!brand || !node) return;
    const head = $(".logo-brand-head", node);
    if (node.classList.contains("is-open")) {
      node.classList.remove("is-open");
      if (head) head.setAttribute("aria-expanded", "false");
      const body = $(".logo-brand-body", node);
      if (body) body.remove();
      state.libraryOpen = null;
    } else {
      $$(".logo-brand", el["card-logo-list"]).forEach((other) => {
        if (other === node) return;
        other.classList.remove("is-open");
        const otherHead = $(".logo-brand-head", other);
        if (otherHead) otherHead.setAttribute("aria-expanded", "false");
        const otherBody = $(".logo-brand-body", other);
        if (otherBody) otherBody.remove();
      });
      node.classList.add("is-open");
      if (head) head.setAttribute("aria-expanded", "true");
      node.insertAdjacentHTML("beforeend", `<div class="logo-brand-body">${brandBodyHtml(brand)}</div>`);
      state.libraryOpen = brandId;
    }
    persist();
  }

  function syncLogoSelection() {
    $$(".logo-tile", el["card-logo-list"]).forEach((tile) => {
      const active = tile.dataset.logoKind === "upload" ? isSelectedUpload(tile.dataset.token) : isSelectedRef(tile.dataset.ref);
      tile.classList.toggle("is-active", active);
      tile.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderCurrentLogo() {
    const img = el["card-logo-current-img"];
    const logo = state.logo;
    if (!logo) {
      img.hidden = true;
      img.removeAttribute("src");
      el["card-logo-current-name"].textContent = "No logo selected";
      el["card-logo-current-meta"].textContent = "Choose one below or upload";
      return;
    }
    img.src = logo.url;
    img.hidden = false;
    img.alt = "";
    el["card-logo-current-name"].textContent = logo.title;
    el["card-logo-current-meta"].textContent = logo.kind === "upload" ? `Uploaded · ${logo.name}` : `${logo.label} · ${logo.fileName}`;
  }

  // ---------------------------------------------------------------------------
  // Starting looks + saved card recipes
  // ---------------------------------------------------------------------------

  function presetSwatchStyle(look) {
    const angle = Number(look.linear_angle) + 90;
    switch (look.bg_type) {
      case "solid":
        return `background:${look.solid_color}`;
      case "linear":
        return `background:linear-gradient(${angle}deg, ${look.linear_from}, ${look.linear_to})`;
      case "radial":
        return `background:radial-gradient(circle at ${Number(look.radial_cx) * 100}% ${Number(look.radial_cy) * 100}%, ${look.radial_core}, ${look.radial_outer})`;
      case "dual":
        return (
          `background:radial-gradient(circle at ${Number(look.dual_cx1) * 100}% ${Number(look.dual_cy1) * 100}%, ${look.dual_core1}, transparent 62%),` +
          `radial-gradient(circle at ${Number(look.dual_cx2) * 100}% ${Number(look.dual_cy2) * 100}%, ${look.dual_core2}, transparent 62%),${look.dual_outer}`
        );
      default:
        return "";
    }
  }

  function renderCardLooks() {
    if (!el["card-look-grid"] || !state.look) return;
    const presets = (state.meta && state.meta.presets) || [];
    el["card-look-grid"].innerHTML = presets
      .map((preset) => {
        const active = bgMatches(state.look, preset.look);
        const checker = preset.look.bg_type === "transparent";
        const style = checker ? "" : ` style="${esc(presetSwatchStyle(preset.look))}"`;
        return `<button type="button" class="card-look${active ? " is-active" : ""}" data-preset="${esc(preset.id)}" aria-pressed="${active ? "true" : "false"}" title="${esc(preset.note)}">
          <span class="card-look-swatch${checker ? " is-checker" : ""}"${style}></span>
          <span class="card-look-name">${esc(preset.label)}</span>
          <span class="card-look-note">${esc(preset.note)}</span>
        </button>`;
      })
      .join("");
  }

  function renderCardRecipes() {
    if (!el["card-recipe-list"]) return;
    const recipes = state.recipes || [];
    el["card-saved-count"].textContent = recipes.length ? `${recipes.length} saved` : "";
    if (!recipes.length) {
      el["card-recipe-list"].innerHTML =
        '<p class="recipe-empty">No saved card looks yet. Shape a card, then Save look — it lands in <code>recipes/cards/</code> as a reusable card recipe.</p>';
      return;
    }
    el["card-recipe-list"].innerHTML = recipes
      .map((recipe) => {
        const look = recipe.look || {};
        const active = state.activeRecipeId === recipe.id;
        const meta = `${aspectLabel(look.aspect)} · ${String(look.format || "png").toUpperCase()}`;
        return `<div class="recipe-item${active ? " is-active" : ""}" data-recipe="${esc(recipe.id)}">
          <button type="button" class="recipe-load" data-action="load" title="Load ${esc(recipe.name)}">
            <span class="recipe-name">${esc(recipe.name)}</span>
            <span class="recipe-meta card-recipe-meta">${esc(meta)}</span>
          </button>
          <button type="button" class="recipe-delete" data-action="delete" title="Delete ${esc(recipe.name)}" aria-label="Delete ${esc(recipe.name)}">
            <svg class="icon icon-sm" aria-hidden="true"><use href="#i-trash"></use></svg>
          </button>
        </div>`;
      })
      .join("");
  }

  function bgFieldsOf(source) {
    const out = {};
    BG_FIELDS.forEach((key) => {
      out[key] = source[key];
    });
    return out;
  }

  function applyPreset(preset) {
    const target = preset && preset.look;
    if (!target) return;
    Object.assign(state.look, bgFieldsOf(target));
    if (target.bg_type === "transparent") state.look.format = "png";
    state.activeRecipeId = null;
    syncAll();
    persist();
    requestPreview(0);
  }

  function loadRecipe(recipe) {
    if (!recipe || !recipe.look) return;
    state.look = coerceLook(recipe.look, defaultLookData());
    state.activeRecipeId = recipe.id;
    state.bounds = null;
    fitCardFrame();
    syncAll();
    persist();
    requestPreview(0);
    toast(`Loaded card look "${recipe.name}".`);
  }

  async function removeRecipe(recipe) {
    const ok = window.confirm(`Delete the saved card look "${recipe.name}"? This removes recipes/cards/${recipe.id}.json.`);
    if (!ok) return;
    try {
      const res = await api(`/api/card-recipes/${encodeURIComponent(recipe.id)}`, { method: "DELETE" });
      state.recipes = res.recipes || [];
      if (state.activeRecipeId === recipe.id) state.activeRecipeId = null;
      renderCardRecipes();
      persist();
      toast(`Deleted card look "${recipe.name}".`);
    } catch (err) {
      toast(err.message || "Could not delete that card look.", true);
    }
  }

  // ---------------------------------------------------------------------------
  // Logo selection
  // ---------------------------------------------------------------------------

  function resetPreviewState() {
    if (state.previewController) {
      try {
        state.previewController.abort();
      } catch (_err) {
        /* ignore */
      }
    }
    state.previewController = null;
    clearTimeout(previewTimer);
    previewTimer = null;
    if (state.previewUrl) {
      URL.revokeObjectURL(state.previewUrl);
      state.previewUrl = null;
    }
    state.hasPreview = false;
    state.previewAspect = null;
    state.previewMs = null;
    state.bounds = null;
    state.previewError = null;
    state.loading = false;
    el["card-preview-img"].removeAttribute("src");
    el["card-preview-img"].hidden = true;
  }

  function selectLogo(next, { request = true } = {}) {
    if (!next) return;
    const prevAuto = state.logo ? autoStemFor(state.logo) : null;
    resetPreviewState();
    state.logo = next;
    if (!prevAuto || state.look.stem === prevAuto || state.look.stem === "logo_card") {
      state.look.stem = autoStemFor(next);
    }
    state.activeRecipeId = null;
    syncLogoSelection();
    renderCurrentLogo();
    syncHotfixUI();
    renderCardLooks();
    renderCardRecipes();
    syncAll();
    persist();
    if (request) requestPreview(0);
  }

  function clearLogo() {
    resetPreviewState();
    state.logo = null;
    state.activeRecipeId = null;
    syncLogoSelection();
    renderCurrentLogo();
    syncHotfixUI();
    renderCardRecipes();
    syncPickers();
    syncOutputUI();
    updateStageMeta();
    updateFrameUI();
    persist();
  }

  function applyHotfix() {
    const hotfix = state.logo && state.logo.hotfix;
    if (!hotfix) return;
    state.look.offset_x = clamp(Math.round(Number(state.look.offset_x) + Number(hotfix.nudge_x || 0)), -MAX_OFFSET, MAX_OFFSET);
    state.look.offset_y = clamp(Math.round(Number(state.look.offset_y) + Number(hotfix.nudge_y || 0)), -MAX_OFFSET, MAX_OFFSET);
    if (Number(hotfix.scale_mod) && Number(hotfix.scale_mod) !== 1) {
      state.look.scale = clamp(roundTo(Number(state.look.scale) * Number(hotfix.scale_mod), 2), 0.1, 3);
    }
    state.activeRecipeId = null;
    renderCardRecipes();
    syncAll();
    persist();
    requestPreview(0);
    toast("Applied the legacy placement tweak.");
  }

  // @@PART3@@

  // ---------------------------------------------------------------------------
  // Controls rail — building and syncing
  // ---------------------------------------------------------------------------

  function fillPercent(value, spec) {
    const span = Number(spec.max) - Number(spec.min);
    const ratio = span === 0 ? 0 : (Number(value) - Number(spec.min)) / span;
    return roundTo(clamp(ratio, 0, 1) * 100, 2);
  }

  function numericFieldHtml(key, spec, prefix) {
    const decimals = decimalsForStep(spec.step);
    const value = Number(state.look[key]);
    const unit = spec.unit ? `<span class="field-unit">${esc(spec.unit)}</span>` : "";
    const hint = spec.hint ? `<p class="field-hint">${esc(spec.hint)}</p>` : "";
    const id = `${prefix}-${key}`;
    return `<div class="field" data-field="${esc(key)}">
      <div class="field-head">
        <label for="${id}-range">${esc(spec.label)}</label>
        <span class="field-value">
          <input class="field-num" id="${id}-num" type="number" data-num-key="${esc(key)}" min="${spec.min}" max="${spec.max}" step="${spec.step}" inputmode="decimal" autocomplete="off" value="${esc(formatNum(value, decimals))}" aria-label="${esc(spec.label)} value">
          ${unit}
        </span>
      </div>
      <input class="range" id="${id}-range" type="range" data-range-key="${esc(key)}" min="${spec.min}" max="${spec.max}" step="${spec.step}" value="${esc(formatNum(value, decimals))}" aria-label="${esc(spec.label)}" style="--fill:${fillPercent(value, spec)}%">
      ${hint}
    </div>`;
  }

  function colorFieldHtml(key, label) {
    const value = state.look[key];
    return `<div class="color-field">
      <span class="color-field-label">${esc(label)}</span>
      <div class="color-field-tools">
        <input type="color" data-color-key="${esc(key)}" value="${esc(value)}" aria-label="${esc(label)} colour">
        <input type="text" class="color-hex" data-hex-key="${esc(key)}" value="${esc(value)}" maxlength="7" spellcheck="false" autocomplete="off" aria-label="${esc(label)} hex value">
      </div>
    </div>`;
  }

  function bgControlsHtml() {
    const look = state.look;
    switch (look.bg_type) {
      case "transparent":
        return `<p class="field-hint">No wash painted behind the logo. Export as PNG to keep the alpha channel — ready to drop onto any wallpaper, slide or store listing.</p>`;
      case "solid":
        return `<div class="color-stack">${colorFieldHtml("solid_color", "Stage colour")}</div>`;
      case "linear":
        return `<div class="color-stack">${colorFieldHtml("linear_from", "From")}${colorFieldHtml("linear_to", "To")}</div>${numericFieldHtml(
          "linear_angle",
          {
            ...NUMERIC_SPECS.linear_angle,
            hint: "0° runs left to right · 90° runs top to bottom · 45° matches the shipped Twilight card.",
          },
          "card-bg",
        )}`;
      case "radial":
        return `<div class="color-stack">${colorFieldHtml("radial_core", "Core glow")}${colorFieldHtml("radial_outer", "Outer falloff")}
          <p class="color-subhead">Core position</p>${numericFieldHtml("radial_cx", NUMERIC_SPECS.radial_cx, "card-bg")}${numericFieldHtml(
            "radial_cy",
            NUMERIC_SPECS.radial_cy,
            "card-bg",
          )}</div>`;
      case "dual":
        return `<div class="color-stack">${colorFieldHtml("dual_core1", "Glow 1")}${colorFieldHtml("dual_core2", "Glow 2")}${colorFieldHtml(
          "dual_outer",
          "Outer falloff",
        )}
          <p class="color-subhead">Glow 1 position</p>${numericFieldHtml("dual_cx1", NUMERIC_SPECS.dual_cx1, "card-bg")}${numericFieldHtml(
            "dual_cy1",
            NUMERIC_SPECS.dual_cy1,
            "card-bg",
          )}
          <p class="color-subhead">Glow 2 position</p>${numericFieldHtml("dual_cx2", NUMERIC_SPECS.dual_cx2, "card-bg")}${numericFieldHtml(
            "dual_cy2",
            NUMERIC_SPECS.dual_cy2,
            "card-bg",
          )}</div>`;
      default:
        return "";
    }
  }

  function renderBgControls() {
    if (!el["card-bg-controls"]) return;
    el["card-bg-controls"].innerHTML = bgControlsHtml();
  }

  function buildStaticControls() {
    el["card-placement-controls"].innerHTML = PLACEMENT_KEYS.map((key) => numericFieldHtml(key, NUMERIC_SPECS[key], "card-ctl")).join("");
    el["card-output-extra"].innerHTML = numericFieldHtml("jpeg_quality", NUMERIC_SPECS.jpeg_quality, "card-ctl");
  }

  function syncNumericInputs(skipEl) {
    const scope = el["card-controls-scroll"];
    if (!scope || !state.look) return;
    Object.entries(NUMERIC_SPECS).forEach(([key, spec]) => {
      const value = Number(state.look[key]);
      const text = formatNum(value, decimalsForStep(spec.step));
      const range = scope.querySelector(`input[type="range"][data-range-key="${key}"]`);
      const num = scope.querySelector(`input[type="number"][data-num-key="${key}"]`);
      if (range && range !== skipEl) {
        range.value = String(value);
        range.style.setProperty("--fill", `${fillPercent(value, spec)}%`);
      }
      if (num && num !== skipEl && num !== document.activeElement) {
        num.value = text;
      }
    });
  }

  function syncPickers() {
    if (!state.look) return;
    const look = state.look;
    $$("button[data-aspect]", el["card-aspect-picker"]).forEach((btn) => {
      const active = btn.dataset.aspect === look.aspect;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    const meta = aspectMeta(look.aspect);
    el["card-aspect-hint"].textContent = `${meta.ratio} · ${meta.width} × ${meta.height} px · 4K ${meta.width * 2} × ${meta.height * 2} px`;

    $$("button[data-bg]", el["card-bg-picker"]).forEach((btn) => {
      const active = btn.dataset.bg === look.bg_type;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    $$("button[data-resolution]", el["card-resolution-picker"]).forEach((btn) => {
      const active = btn.dataset.resolution === state.resolution;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    $$("button[data-format]", el["card-format-picker"]).forEach((btn) => {
      const active = btn.dataset.format === look.format;
      const blocked = btn.dataset.format === "jpg" && look.bg_type === "transparent";
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
      btn.disabled = blocked;
      btn.title = blocked ? "Clear backgrounds need PNG to keep transparency." : "";
    });
    el["card-crop"].checked = look.crop !== false;
    if (document.activeElement !== el["card-stem"]) el["card-stem"].value = look.stem;
    el["card-guides-toggle"].setAttribute("aria-pressed", state.guides ? "true" : "false");
  }

  function syncOutputUI() {
    if (!state.look) return;
    const look = state.look;
    const resLabel = state.resolution === "4k" ? "4K" : "1080p";
    el["card-stem-suffix"].textContent = `_${state.resolution}.${look.format}`;
    let formatHint;
    if (look.bg_type === "transparent") formatHint = "Clear backgrounds export as PNG so the alpha channel survives.";
    else if (look.format === "jpg") formatHint = `Flattened JPG at ${resLabel} · quality ${Math.round(look.jpeg_quality)}.`;
    else formatHint = `PNG at ${resLabel}. Set the background to Clear and the card stays transparent.`;
    el["card-format-hint"].textContent = formatHint;
    el["card-output-extra"].hidden = look.format !== "jpg";
    if (look.format === "jpg") syncNumericInputs();
    updateRenderUI();
  }

  function syncHotfixUI() {
    if (!el["card-hotfix-row"]) return;
    const hotfix = state.logo && state.logo.hotfix;
    el["card-hotfix-row"].hidden = !hotfix;
    if (!hotfix) return;
    const nx = Number(hotfix.nudge_x || 0);
    const ny = Number(hotfix.nudge_y || 0);
    const sm = Number(hotfix.scale_mod || 1);
    const parts = [];
    if (nx || ny) parts.push(`nudge ${nx > 0 ? "+" : ""}${nx} / ${ny > 0 ? "+" : ""}${ny} px`);
    if (sm !== 1) parts.push(`scale ×${formatNum(sm, 2)}`);
    el["card-hotfix-note"].textContent = parts.length ? `Shipped placement: ${parts.join(" · ")}.` : "Shipped placement matches the default.";
  }

  function updateRenderUI() {
    if (!el["card-render-button"] || !state.look) return;
    const hasLogo = Boolean(state.logo);
    el["card-render-button"].disabled = !hasLogo || state.rendering;
    el["card-render-dims"].textContent = `${state.resolution} · ${state.look.format.toUpperCase()}`;
    if (!hasLogo) {
      el["card-output-note"].textContent = "Pick a logo to enable rendering.";
      return;
    }
    const root = folderName(state.meta && state.meta.output_dir);
    el["card-output-note"].textContent = `Saves to ${root}/cards/${state.logo.slug}/${state.look.stem}_${state.resolution}.${state.look.format}`;
  }

  function syncAll() {
    if (!state.look) return;
    syncPickers();
    renderBgControls();
    syncNumericInputs();
    syncOutputUI();
    renderCardLooks();
    renderCardRecipes();
    syncLogoSelection();
    renderCurrentLogo();
    syncHotfixUI();
    updateStageMeta();
    updateBgSpecDisplay();
    updateFrameUI();
  }

  // @@PART4@@

  // ---------------------------------------------------------------------------
  // Stage: status, frame fitting, guides and logo placement
  // ---------------------------------------------------------------------------

  function setStatus(kind, text) {
    const cls = kind === "ready" ? " is-ready" : kind === "busy" ? " is-busy" : kind === "error" ? " is-error" : "";
    el["card-status-dot"].className = "status-dot" + cls;
    el["card-status-text"].textContent = text;
  }

  function fitCardFrame() {
    const viewport = el["card-stage-viewport"];
    const frame = el["card-frame"];
    if (!viewport || !frame || !state.look) return;
    const [bw, bh] = logicalSize(state.look.aspect);
    frame.style.setProperty("--card-ratio", `${bw} / ${bh}`);
    if (el["card-workbench"].hidden) return;
    const rect = viewport.getBoundingClientRect();
    const narrow = window.matchMedia("(max-width: 1060px)").matches;
    let width;
    if (narrow) {
      const maxH = Math.max(200, window.innerHeight * 0.68);
      const availableW = rect.width > 10 ? rect.width - 2 : 320;
      width = Math.min(availableW, maxH * (bw / bh));
    } else {
      if (rect.width < 10 || rect.height < 10) return;
      const availH = Math.max(160, rect.height - 12);
      width = Math.min(rect.width - 2, availH * (bw / bh));
    }
    width = Math.floor(Math.max(160, width));
    frame.style.setProperty("--frame-w", `${width}px`);
  }

  function queueFrameFit() {
    if (frameFitQueued) return;
    frameFitQueued = true;
    requestAnimationFrame(() => {
      frameFitQueued = false;
      fitCardFrame();
    });
  }

  function positionMarginBox() {
    if (!state.look) return;
    const [lw, lh] = logicalSize(state.look.aspect);
    const m = Number(state.look.margin);
    const mx = clamp((m / lw) * 100, 0, 50);
    const my = clamp((m / lh) * 100, 0, 50);
    const node = el["card-margin-box"];
    node.style.left = `${mx}%`;
    node.style.right = `${mx}%`;
    node.style.top = `${my}%`;
    node.style.bottom = `${my}%`;
  }

  function positionLogoBox() {
    const box = el["card-logo-box"];
    if (!box) return;
    const bounds = state.bounds;
    if (!bounds || !state.logo || !state.hasPreview || state.previewAspect !== state.look.aspect) {
      box.hidden = true;
      return;
    }
    const [lw, lh] = logicalSize(state.look.aspect);
    const dx = (Number(state.look.offset_x) - Number(state.boundsOffsetX || 0)) / lw;
    const dy = (Number(state.look.offset_y) - Number(state.boundsOffsetY || 0)) / lh;
    box.hidden = false;
    box.style.left = `${(Number(bounds.x) + dx) * 100}%`;
    box.style.top = `${(Number(bounds.y) + dy) * 100}%`;
    box.style.width = `${Number(bounds.w) * 100}%`;
    box.style.height = `${Number(bounds.h) * 100}%`;
    box.setAttribute(
      "aria-label",
      `Logo position. Horizontal nudge ${Math.round(Number(state.look.offset_x))} px, vertical nudge ${Math.round(Number(state.look.offset_y))} px. Drag to move, or use arrow keys.`,
    );
  }

  function renderGuides() {
    if (!el["card-guides"]) return;
    const hasLogo = Boolean(state.logo);
    const aspectOk = state.hasPreview && state.previewAspect === state.look.aspect;
    const show = hasLogo && aspectOk;
    el["card-guides"].hidden = !(show && state.guides);
    el["card-margin-box"].hidden = !state.guides;
    el["card-center-mark"].hidden = !state.guides;
    if (!show) {
      el["card-logo-box"].hidden = true;
      return;
    }
    positionMarginBox();
    positionLogoBox();
    if (!state.guides) el["card-logo-box"].hidden = true;
  }

  function updateFrameUI() {
    if (!el["card-frame"] || !state.look) return;
    const frame = el["card-frame"];
    const hasLogo = Boolean(state.logo);
    const aspectOk = state.hasPreview && state.previewAspect === state.look.aspect;
    const showImg = hasLogo && aspectOk && !state.previewError;
    frame.classList.toggle("is-empty", !hasLogo);
    frame.classList.toggle("has-image", hasLogo && aspectOk);
    frame.classList.toggle("is-transparent", hasLogo && state.look.bg_type === "transparent");
    frame.classList.toggle("is-refreshing", Boolean(state.loading) && state.hasPreview && !drag);
    frame.classList.toggle("show-guides", Boolean(state.guides));
    el["card-checker"].hidden = !(showImg && state.look.bg_type === "transparent");
    el["card-preview-img"].hidden = !showImg;
    el["card-empty-state"].hidden = hasLogo;

    const overlay = el["card-frame-loading"];
    const showError = Boolean(state.previewError) && hasLogo;
    const showBusy = Boolean(state.loading) && hasLogo && !showImg && !showError;
    if (showError) {
      overlay.hidden = false;
      overlay.classList.add("is-error");
      el["card-frame-loading-text"].textContent = `${state.previewError} Click to retry.`;
    } else if (showBusy) {
      overlay.hidden = false;
      overlay.classList.remove("is-error");
      el["card-frame-loading-text"].textContent = "Rendering card preview…";
    } else {
      overlay.hidden = true;
      overlay.classList.remove("is-error");
    }
    renderGuides();
    updateRenderUI();
  }

  // ---------------------------------------------------------------------------
  // Live preview pipeline
  // ---------------------------------------------------------------------------

  function currentLogoRequest() {
    if (!state.logo) return null;
    return state.logo.kind === "upload" ? { logo_token: state.logo.token } : { logo_ref: state.logo.ref };
  }

  function requestPreview(delay = 60) {
    if (!state.logo) return;
    clearTimeout(previewTimer);
    previewTimer = null;
    if (delay <= 0) {
      runPreview();
      return;
    }
    previewTimer = setTimeout(() => {
      previewTimer = null;
      runPreview();
    }, delay);
  }

  function failPreview(seq, message) {
    if (seq !== state.previewSeq) return;
    state.loading = false;
    state.previewError = message || "Card preview failed.";
    state.previewController = null;
    setStatus("error", "Preview failed");
    updateFrameUI();
  }

  async function runPreview() {
    if (!state.logo || !state.look) return;
    const logoReq = currentLogoRequest();
    if (!logoReq) return;
    if (state.previewController) {
      try {
        state.previewController.abort();
      } catch (_err) {
        /* ignore */
      }
    }
    const controller = new AbortController();
    state.previewController = controller;
    const seq = ++state.previewSeq;
    const sentLook = lookPayload();
    state.loading = true;
    state.previewError = null;
    setStatus("busy", state.hasPreview ? "Updating preview…" : "Rendering card preview…");
    updateFrameUI();

    let res;
    try {
      res = await fetch("/api/card/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...logoReq,
          look: sentLook,
          client_id: `${state.clientId}:card`,
          seq,
        }),
        signal: controller.signal,
      });
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (seq !== state.previewSeq) return;
      failPreview(seq, "Could not reach the local Studio server. Is facet studio still running?");
      return;
    }
    if (seq !== state.previewSeq) return;
    if (res.status === 409) return;

    if (!res.ok) {
      const info = await readError(res);
      if (seq !== state.previewSeq) return;
      if (info.status === 404) {
        const message = info.message || "That logo is no longer available.";
        if (logoReq.logo_token) {
          state.uploads = state.uploads.filter((row) => row.token !== logoReq.logo_token);
          if (state.logo && state.logo.kind === "upload" && state.logo.token === logoReq.logo_token) {
            state.logo = null;
          }
        }
        clearLogo();
        renderLibrary();
        toast(message, true);
        return;
      }
      failPreview(seq, info.message || "Card preview failed.");
      return;
    }

    let blob;
    try {
      blob = await res.blob();
    } catch (_err) {
      if (seq !== state.previewSeq) return;
      failPreview(seq, "Could not read the preview image.");
      return;
    }
    if (seq !== state.previewSeq) return;

    let bounds = null;
    const rawBounds = res.headers.get("X-Card-Bounds");
    if (rawBounds) {
      try {
        bounds = JSON.parse(rawBounds);
      } catch (_err) {
        bounds = null;
      }
    }
    const msHeader = res.headers.get("X-Card-Ms");
    const url = URL.createObjectURL(blob);
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = url;
    el["card-preview-img"].src = url;
    state.bounds = bounds;
    state.boundsOffsetX = Number(sentLook.offset_x);
    state.boundsOffsetY = Number(sentLook.offset_y);
    state.previewAspect = sentLook.aspect;
    state.previewMs = msHeader !== null && msHeader !== "" && Number.isFinite(Number(msHeader)) ? Number(msHeader) : null;
    state.hasPreview = true;
    state.loading = false;
    state.previewError = null;
    state.previewController = null;
    setStatus("ready", "Live preview");
    updateStageMeta();
    updateFrameUI();
  }

  // ---------------------------------------------------------------------------
  // Dragging the logo + keyboard nudges
  // ---------------------------------------------------------------------------

  function beginDrag(event) {
    if (!state.logo || !state.bounds || !state.hasPreview || state.previewAspect !== state.look.aspect) return;
    if (event.pointerType === "mouse" && event.button !== 0) return;
    const frameRect = el["card-frame"].getBoundingClientRect();
    if (frameRect.width < 10 || frameRect.height < 10) return;
    event.preventDefault();
    clearTimeout(previewTimer);
    previewTimer = null;
    drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      startOffsetX: Number(state.look.offset_x),
      startOffsetY: Number(state.look.offset_y),
      frameW: frameRect.width,
      frameH: frameRect.height,
      moved: false,
    };
    try {
      el["card-logo-box"].setPointerCapture(event.pointerId);
    } catch (_err) {
      /* pointer capture can fail on synthetic events */
    }
    el["card-logo-box"].classList.add("is-dragging");
    el["card-frame"].classList.add("is-dragging");
    el["card-logo-box"].focus({ preventScroll: true });
  }

  function moveDrag(event) {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const [lw, lh] = logicalSize(state.look.aspect);
    let dx = event.clientX - drag.startX;
    let dy = event.clientY - drag.startY;
    if (event.shiftKey) {
      if (Math.abs(dx) >= Math.abs(dy)) dy = 0;
      else dx = 0;
    }
    const nx = clamp(Math.round(drag.startOffsetX + (dx / drag.frameW) * lw), -MAX_OFFSET, MAX_OFFSET);
    const ny = clamp(Math.round(drag.startOffsetY + (dy / drag.frameH) * lh), -MAX_OFFSET, MAX_OFFSET);
    if (nx === Number(state.look.offset_x) && ny === Number(state.look.offset_y)) return;
    drag.moved = true;
    state.look.offset_x = nx;
    state.look.offset_y = ny;
    if (state.activeRecipeId) {
      state.activeRecipeId = null;
      renderCardRecipes();
    }
    syncNumericInputs();
    positionLogoBox();
    updateStageMeta();
    persist();
    requestPreview(70);
  }

  function endDrag(event) {
    if (!drag) return;
    if (event && event.pointerId !== undefined && event.pointerId !== drag.pointerId) return;
    const moved = drag.moved;
    const pointerId = drag.pointerId;
    drag = null;
    try {
      el["card-logo-box"].releasePointerCapture(pointerId);
    } catch (_err) {
      /* already released */
    }
    el["card-logo-box"].classList.remove("is-dragging");
    el["card-frame"].classList.remove("is-dragging");
    updateFrameUI();
    if (moved) {
      persist();
      requestPreview(0);
    }
  }

  function nudgeLogo(dx, dy) {
    if (!state.logo) return;
    const nx = clamp(Math.round(Number(state.look.offset_x) + dx), -MAX_OFFSET, MAX_OFFSET);
    const ny = clamp(Math.round(Number(state.look.offset_y) + dy), -MAX_OFFSET, MAX_OFFSET);
    if (nx === Number(state.look.offset_x) && ny === Number(state.look.offset_y)) return;
    state.look.offset_x = nx;
    state.look.offset_y = ny;
    if (state.activeRecipeId) {
      state.activeRecipeId = null;
      renderCardRecipes();
    }
    syncNumericInputs();
    positionLogoBox();
    updateStageMeta();
    persist();
    requestPreview(80);
  }

  function centerLogo() {
    if (!state.logo) return;
    if (Number(state.look.offset_x) === 0 && Number(state.look.offset_y) === 0) return;
    state.look.offset_x = 0;
    state.look.offset_y = 0;
    if (state.activeRecipeId) {
      state.activeRecipeId = null;
      renderCardRecipes();
    }
    syncNumericInputs();
    positionLogoBox();
    updateStageMeta();
    persist();
    requestPreview(0);
    toast("Logo snapped back to the geometric centre.");
  }

  // @@PART5@@

  // ---------------------------------------------------------------------------
  // Mode switching
  // ---------------------------------------------------------------------------

  function modeFromLocation() {
    return String(location.hash || "").toLowerCase() === "#cards" ? "cards" : "backdrops";
  }

  function setMode(mode, { updateHash = true } = {}) {
    const next = mode === "cards" ? "cards" : "backdrops";
    state.mode = next;
    el["studio-shell"].dataset.mode = next;
    $$("button[data-mode]", el["mode-switch"]).forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.dataset.mode === next ? "true" : "false");
    });
    el["backdrops-workbench"].hidden = next !== "backdrops";
    el["card-workbench"].hidden = next !== "cards";
    if (updateHash) {
      const base = location.pathname + location.search;
      if (next === "cards" && location.hash !== "#cards") {
        history.replaceState(null, "", base + "#cards");
      } else if (next === "backdrops" && location.hash === "#cards") {
        history.replaceState(null, "", base);
      }
    }
    if (next === "cards") {
      queueFrameFit();
      setTimeout(queueFrameFit, 60);
    } else {
      window.dispatchEvent(new Event("resize"));
    }
  }

  function bindModeSwitch() {
    if (!el["mode-switch"]) return;
    el["mode-switch"].addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-mode]");
      if (!btn) return;
      setMode(btn.dataset.mode);
    });
    window.addEventListener("hashchange", () => {
      const wanted = modeFromLocation();
      if (wanted !== state.mode) setMode(wanted, { updateHash: false });
    });
  }

  // ---------------------------------------------------------------------------
  // Uploading a logo
  // ---------------------------------------------------------------------------

  const UPLOAD_NOTE = "PNG · transparent works best";

  function setUploadBusy(busy, note) {
    state.uploadBusy = Boolean(busy);
    el["card-upload-btn"].classList.toggle("is-busy", state.uploadBusy);
    el["card-upload-btn"].disabled = state.uploadBusy;
    el["card-upload-input"].disabled = state.uploadBusy;
    if (note !== undefined) el["card-upload-note"].textContent = note;
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Could not read that file."));
      reader.readAsDataURL(file);
    });
  }

  async function uploadLogoFile(file) {
    if (!file || state.uploadBusy) return;
    const mime = String(file.type || "").toLowerCase();
    if (!["image/png", "image/jpeg", "image/webp"].includes(mime)) {
      toast("Use a PNG, JPG or WebP logo.", true);
      return;
    }
    if (file.size > 15 * 1024 * 1024) {
      toast("That logo is larger than 15 MB.", true);
      return;
    }
    setUploadBusy(true, "Uploading…");
    try {
      const data = await readFileAsDataUrl(file);
      if (!data) throw new Error("Could not read that file.");
      const res = await api("/api/cards/upload", {
        method: "POST",
        body: { filename: file.name, data },
      });
      const entry = res && res.logo;
      if (!entry || !entry.token) throw new Error("The server did not return an upload token.");
      if (!entry.url) entry.url = `/api/cards/uploads/${encodeURIComponent(entry.token)}`;
      state.uploads = state.uploads.filter((row) => row.token !== entry.token);
      state.uploads.unshift(entry);
      renderLibrary();
      selectLogo(makeUploadLogo(entry));
      const activeTile = $(".logo-tile.is-active", el["card-logo-list"]);
      if (activeTile && activeTile.scrollIntoView) activeTile.scrollIntoView({ block: "nearest" });
      toast(`Uploaded “${entry.name}”.`);
    } catch (err) {
      toast(err.message || "Could not upload that logo.", true);
    } finally {
      setUploadBusy(false, UPLOAD_NOTE);
      el["card-upload-input"].value = "";
    }
  }

  // ---------------------------------------------------------------------------
  // Left rail: library, looks and saved recipes
  // ---------------------------------------------------------------------------

  function findBrand(brandId) {
    return ((state.meta && state.meta.brands) || []).find((row) => row.id === brandId) || null;
  }

  function findRefLogo(ref) {
    const brands = (state.meta && state.meta.brands) || [];
    for (const brand of brands) {
      const entry = (brand.logos || []).find((logo) => logo.ref === ref);
      if (entry) return makeRefLogo(brand, entry);
    }
    return null;
  }

  function onLogoListClick(event) {
    const head = event.target.closest(".logo-brand-head");
    if (head) {
      const brand = head.closest(".logo-brand");
      if (brand) toggleBrand(brand.dataset.brand);
      return;
    }
    const tile = event.target.closest(".logo-tile");
    if (!tile) return;
    if (tile.dataset.logoKind === "upload") {
      const entry = state.uploads.find((row) => row.token === tile.dataset.token);
      if (entry) selectLogo(makeUploadLogo(entry));
      return;
    }
    const brand = findBrand(tile.dataset.brandId);
    const entry = brand && (brand.logos || []).find((logo) => logo.ref === tile.dataset.ref);
    if (brand && entry) selectLogo(makeRefLogo(brand, entry));
  }

  function onCategoryClick(event) {
    const btn = event.target.closest("button[data-category]");
    if (!btn) return;
    const next = ["all", "networks", "companies"].includes(btn.dataset.category) ? btn.dataset.category : "all";
    if (state.category === next) return;
    state.category = next;
    $$("button[data-category]", el["card-logo-category"]).forEach((node) => {
      const active = node.dataset.category === next;
      node.classList.toggle("is-active", active);
      node.setAttribute("aria-pressed", active ? "true" : "false");
    });
    filterLibrary();
  }

  function onPresetClick(event) {
    const btn = event.target.closest("button[data-preset]");
    if (!btn) return;
    const preset = ((state.meta && state.meta.presets) || []).find((row) => row.id === btn.dataset.preset);
    if (preset) applyPreset(preset);
  }

  function onRecipeListClick(event) {
    const item = event.target.closest(".recipe-item");
    if (!item) return;
    const recipe = state.recipes.find((row) => row.id === item.dataset.recipe);
    if (!recipe) return;
    const actionBtn = event.target.closest("button[data-action]");
    const action = actionBtn ? actionBtn.dataset.action : "load";
    if (action === "delete") removeRecipe(recipe);
    else loadRecipe(recipe);
  }

  function bindLeftRail() {
    el["card-logo-list"].addEventListener("click", onLogoListClick);
    el["card-logo-category"].addEventListener("click", onCategoryClick);
    el["card-look-grid"].addEventListener("click", onPresetClick);
    el["card-recipe-list"].addEventListener("click", onRecipeListClick);

    el["card-logo-search"].addEventListener("input", () => {
      state.search = el["card-logo-search"].value || "";
      filterLibrary();
    });

    el["card-upload-btn"].addEventListener("click", () => {
      if (!state.uploadBusy) el["card-upload-input"].click();
    });
    el["card-upload-input"].addEventListener("change", () => {
      const file = el["card-upload-input"].files && el["card-upload-input"].files[0];
      if (file) uploadLogoFile(file);
    });

    // Drop a logo file anywhere on the current-logo tile to upload it.
    const current = el["card-logo-current"];
    if (current) {
      ["dragenter", "dragover"].forEach((type) =>
        current.addEventListener(type, (event) => {
          if (event.dataTransfer && Array.from(event.dataTransfer.types || []).includes("Files")) {
            event.preventDefault();
            current.classList.add("is-dropping");
          }
        }),
      );
      ["dragleave", "dragend"].forEach((type) =>
        current.addEventListener(type, () => current.classList.remove("is-dropping")),
      );
      current.addEventListener("drop", (event) => {
        current.classList.remove("is-dropping");
        const files = event.dataTransfer && event.dataTransfer.files;
        if (files && files.length) {
          event.preventDefault();
          uploadLogoFile(files[0]);
        }
      });
    }
  }

  // @@PART6@@

  // ---------------------------------------------------------------------------
  // Look editing
  // ---------------------------------------------------------------------------

  function setActiveRecipeNone() {
    if (state.activeRecipeId === null) return;
    state.activeRecipeId = null;
    renderCardRecipes();
  }

  function updateBgSpecDisplay() {
    if (!el["card-bg-spec"] || !state.look) return;
    el["card-bg-spec"].textContent = `bg spec · ${bgSpec(state.look)}`;
  }

  function updateStageMeta() {
    const logo = state.logo;
    if (!logo) {
      el["card-stage-kicker"].textContent = "Logo card";
      el["card-stage-title"].textContent = "Untitled card";
      el["card-stage-stats"].textContent = "";
      el["card-center-btn"].disabled = true;
      return;
    }
    el["card-center-btn"].disabled = false;
    const [lw, lh] = logicalSize(state.look.aspect);
    const kicker = logo.kind === "upload" ? "Uploaded logo" : `${logo.category === "networks" ? "Network" : "Company"} · ${logo.label}`;
    el["card-stage-kicker"].textContent = kicker;
    el["card-stage-title"].textContent = logo.title;
    const ox = Math.round(Number(state.look.offset_x));
    const oy = Math.round(Number(state.look.offset_y));
    const parts = [`${lw}×${lh}`, `nudge ${ox}, ${oy}`];
    if (state.hasPreview && state.previewMs !== null && state.previewMs !== undefined) parts.push(`${Math.round(state.previewMs)} ms`);
    el["card-stage-stats"].textContent = parts.join(" · ");
  }

  function changeAspect(next) {
    if (!ASPECT_IDS.includes(next) || !state.look || state.look.aspect === next) return;
    state.look.aspect = next;
    state.bounds = null;
    setActiveRecipeNone();
    fitCardFrame();
    syncAll();
    persist();
    requestPreview(0);
  }

  function changeBgType(next) {
    if (!BG_TYPES.includes(next) || !state.look || state.look.bg_type === next) return;
    state.look.bg_type = next;
    if (next === "transparent") state.look.format = "png";
    setActiveRecipeNone();
    syncAll();
    persist();
    requestPreview(0);
  }

  function changeFormat(next) {
    if (!["png", "jpg"].includes(next) || !state.look || state.look.format === next) return;
    if (next === "jpg" && state.look.bg_type === "transparent") {
      toast("Clear backgrounds need PNG to keep transparency. Add a background first.", true);
      syncPickers();
      return;
    }
    state.look.format = next;
    setActiveRecipeNone();
    syncAll();
    persist();
  }

  function changeResolution(next) {
    if (!["1080p", "4k"].includes(next) || state.resolution === next) return;
    state.resolution = next;
    syncPickers();
    syncOutputUI();
    persist();
  }

  function applyHexEdit(key, hex) {
    if (!state.look || !HEX_KEYS.includes(key) || state.look[key] === hex) return false;
    state.look[key] = hex;
    setActiveRecipeNone();
    updateBgSpecDisplay();
    renderCardLooks();
    persist();
    requestPreview(70);
    return true;
  }

  function updateAfterNumericEdit(key, value) {
    renderCardLooks();
    syncOutputUI();
    if (PLACEMENT_KEYS.includes(key)) {
      updateStageMeta();
      updateFrameUI();
      persist();
      requestPreview(70);
      return;
    }
    if (key === "jpeg_quality") {
      persist();
      return;
    }
    updateBgSpecDisplay();
    persist();
    requestPreview(70);
  }

  function handleNumericInput(target, isCommit) {
    if (!state.look) return;
    const isRange = target.matches('input[type="range"][data-range-key]');
    const isNum = target.matches('input[type="number"][data-num-key]');
    if (!isRange && !isNum) return;
    const key = isRange ? target.dataset.rangeKey : target.dataset.numKey;
    const spec = NUMERIC_SPECS[key];
    if (!spec) return;
    const decimals = decimalsForStep(spec.step);
    const raw = String(target.value ?? "").trim();
    if (isNum && !raw) {
      if (isCommit) target.value = formatNum(Number(state.look[key]), decimals);
      return;
    }
    const parsed = Number(raw);
    if (!Number.isFinite(parsed)) {
      if (isCommit) target.value = formatNum(Number(state.look[key]), decimals);
      return;
    }
    const value = roundTo(clamp(parsed, spec.min, spec.max), decimals);
    const current = Number(state.look[key]);
    const changed = !Number.isFinite(current) || Math.abs(current - value) > 1e-9;
    if (changed) {
      state.look[key] = value;
      setActiveRecipeNone();
    }
    const scope = el["card-controls-scroll"];
    const range = scope.querySelector(`input[type="range"][data-range-key="${key}"]`);
    const num = scope.querySelector(`input[type="number"][data-num-key="${key}"]`);
    if (range) {
      range.value = String(value);
      range.style.setProperty("--fill", `${fillPercent(value, spec)}%`);
    }
    if (num && num !== target) num.value = formatNum(value, decimals);
    if (isNum && isCommit) target.value = formatNum(value, decimals);
    if (changed) updateAfterNumericEdit(key, value);
  }

  function handleHexInput(target, isCommit) {
    if (!state.look) return;
    const key = target.dataset.hexKey;
    if (!key || !HEX_KEYS.includes(key)) return;
    const field = target.closest(".color-field");
    const picker = field ? field.querySelector('input[type="color"]') : null;
    if (!isCommit) {
      const cleaned = String(target.value || "").trim().replace(/^#/, "");
      if (!/^[0-9a-fA-F]{6}$/.test(cleaned)) return;
      const hex = "#" + cleaned.toLowerCase();
      if (picker) picker.value = hex;
      applyHexEdit(key, hex);
      return;
    }
    const hex = normalizeHex(target.value, true);
    if (!hex) {
      target.value = state.look[key];
      return;
    }
    target.value = hex;
    if (picker) picker.value = hex;
    applyHexEdit(key, hex);
  }

  function onControlsInput(event) {
    const target = event.target;
    if (!target || !target.matches || !state.look) return;
    if (target.matches('input[type="color"][data-color-key]')) {
      const key = target.dataset.colorKey;
      const hex = normalizeHex(target.value, true);
      if (!hex) return;
      const field = target.closest(".color-field");
      const text = field ? field.querySelector(".color-hex") : null;
      if (text) text.value = hex;
      applyHexEdit(key, hex);
      return;
    }
    if (target.matches('input.color-hex[data-hex-key]')) {
      handleHexInput(target, false);
      return;
    }
    handleNumericInput(target, false);
  }

  function onControlsChange(event) {
    const target = event.target;
    if (!target || !target.matches || !state.look) return;
    if (target.matches('input.color-hex[data-hex-key]')) {
      handleHexInput(target, true);
      return;
    }
    if (target.matches('input[type="number"][data-num-key]')) {
      handleNumericInput(target, true);
      return;
    }
    if (target === el["card-crop"]) {
      const next = Boolean(target.checked);
      if (state.look.crop === next) return;
      state.look.crop = next;
      setActiveRecipeNone();
      persist();
      requestPreview(0);
      return;
    }
    if (target === el["card-stem"]) {
      commitStem();
    }
  }

  function onAspectClick(event) {
    const btn = event.target.closest("button[data-aspect]");
    if (btn) changeAspect(btn.dataset.aspect);
  }

  function onBgPickerClick(event) {
    const btn = event.target.closest("button[data-bg]");
    if (btn) changeBgType(btn.dataset.bg);
  }

  function onFormatClick(event) {
    const btn = event.target.closest("button[data-format]");
    if (btn) changeFormat(btn.dataset.format);
  }

  function onResolutionClick(event) {
    const btn = event.target.closest("button[data-resolution]");
    if (btn) changeResolution(btn.dataset.resolution);
  }

  function commitStem() {
    if (!state.look) return;
    const cleaned = String(el["card-stem"].value || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 48);
    const next = cleaned || "logo_card";
    if (state.look.stem !== next) {
      state.look.stem = next;
      setActiveRecipeNone();
    }
    el["card-stem"].value = state.look.stem;
    syncOutputUI();
    persist();
  }

  function onStemInput() {
    if (!state.look) return;
    const cleaned = String(el["card-stem"].value || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 48);
    if (!cleaned) return;
    if (state.look.stem !== cleaned) {
      state.look.stem = cleaned;
      setActiveRecipeNone();
      syncOutputUI();
      persist();
    }
  }

  function resetPlacement() {
    if (!state.look) return;
    const defaults = defaultLookData();
    PLACEMENT_KEYS.forEach((key) => {
      const fallback = key === "scale" || key === "opacity" ? 1 : key === "margin" ? 240 : 0;
      state.look[key] = Number(defaults[key] ?? fallback);
    });
    state.look.margin = Math.round(state.look.margin);
    state.look.offset_x = Math.round(state.look.offset_x);
    state.look.offset_y = Math.round(state.look.offset_y);
    state.look.crop = defaults.crop !== false;
    state.bounds = null;
    setActiveRecipeNone();
    syncAll();
    persist();
    requestPreview(0);
    toast("Placement reset — centred, full scale, default safe margin.");
  }

  function resetCardLook() {
    const defaults = defaultLookData();
    state.look = coerceLook(defaults, defaults);
    if (state.logo) state.look.stem = autoStemFor(state.logo);
    state.activeRecipeId = null;
    state.bounds = null;
    fitCardFrame();
    syncAll();
    persist();
    if (state.logo) requestPreview(0);
    toast("Card look reset to the default.");
  }

  async function copyText(text) {
    let copied = false;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        copied = true;
      }
    } catch (_err) {
      copied = false;
    }
    if (!copied) {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.top = "-1000px";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try {
        copied = document.execCommand("copy");
      } catch (_err) {
        copied = false;
      }
      area.remove();
    }
    return copied;
  }

  async function copyRecipeJson() {
    if (!state.look) return;
    const active = (state.recipes || []).find((row) => row.id === state.activeRecipeId);
    const payload = { name: active ? active.name : "Card look", look: lookPayload() };
    const copied = await copyText(JSON.stringify(payload, null, 2));
    toast(copied ? "Card recipe JSON copied — paste it into recipes/cards/." : "Could not copy — use Save look instead.", !copied);
  }

  async function copyBgSpec() {
    if (!state.look) return;
    const spec = bgSpec(state.look);
    const copied = await copyText(spec);
    toast(copied ? `Copied bg spec: ${spec}` : "Could not copy the background spec.", !copied);
  }

  function bindControls() {
    el["card-controls-scroll"].addEventListener("input", onControlsInput);
    el["card-controls-scroll"].addEventListener("change", onControlsChange);
    el["card-aspect-picker"].addEventListener("click", onAspectClick);
    el["card-bg-picker"].addEventListener("click", onBgPickerClick);
    el["card-format-picker"].addEventListener("click", onFormatClick);
    el["card-resolution-picker"].addEventListener("click", onResolutionClick);
    el["card-stem"].addEventListener("input", onStemInput);
    el["card-apply-hotfix"].addEventListener("click", applyHotfix);
    el["card-reset-placement"].addEventListener("click", resetPlacement);
    el["card-copy-recipe"].addEventListener("click", copyRecipeJson);
    el["card-copy-bgspec"].addEventListener("click", copyBgSpec);
  }

  // ---------------------------------------------------------------------------
  // Stage tools: centre, guides, dragging and keyboard nudges
  // ---------------------------------------------------------------------------

  function bindStage() {
    el["card-center-btn"].addEventListener("click", centerLogo);
    el["card-guides-toggle"].addEventListener("click", () => {
      state.guides = !state.guides;
      syncPickers();
      updateFrameUI();
      persist();
    });
    el["card-frame-loading"].addEventListener("click", () => {
      if (state.previewError && state.logo) requestPreview(0);
    });

    const box = el["card-logo-box"];
    box.addEventListener("pointerdown", beginDrag);
    box.addEventListener("pointermove", moveDrag);
    box.addEventListener("pointerup", endDrag);
    box.addEventListener("pointercancel", endDrag);
    box.addEventListener("lostpointercapture", (event) => {
      if (drag && event.pointerId === drag.pointerId) endDrag(event);
    });
    box.addEventListener("dragstart", (event) => event.preventDefault());
    box.addEventListener("keydown", (event) => {
      if (!state.logo) return;
      const step = event.shiftKey ? 10 : 1;
      let dx = 0;
      let dy = 0;
      switch (event.key) {
        case "ArrowLeft":
          dx = -step;
          break;
        case "ArrowRight":
          dx = step;
          break;
        case "ArrowUp":
          dy = -step;
          break;
        case "ArrowDown":
          dy = step;
          break;
        case "Home":
          event.preventDefault();
          centerLogo();
          return;
        default:
          return;
      }
      event.preventDefault();
      nudgeLogo(dx, dy);
    });
  }

  // @@PART7@@

  // ---------------------------------------------------------------------------
  // Save dialog, final render and result dialog
  // ---------------------------------------------------------------------------

  function syncModalClass() {
    const open = Boolean(document.querySelector("dialog[open]"));
    document.body.classList.toggle("is-modal-open", open);
  }

  function openSaveDialog() {
    if (!state.look) return;
    el["card-save-error"].hidden = true;
    el["card-save-error"].textContent = "";
    const active = (state.recipes || []).find((row) => row.id === state.activeRecipeId);
    el["card-look-name"].value = active ? active.name : "";
    if (!el["card-save-dialog"].open) {
      el["card-save-dialog"].showModal();
      syncModalClass();
      setTimeout(() => {
        el["card-look-name"].focus();
        el["card-look-name"].select();
      }, 30);
    }
  }

  async function submitSaveDialog(event) {
    event.preventDefault();
    const name = el["card-look-name"].value.trim();
    if (!name) {
      el["card-save-error"].textContent = "Give this card look a name first.";
      el["card-save-error"].hidden = false;
      el["card-look-name"].focus();
      return;
    }
    el["card-save-error"].hidden = true;
    el["card-save-confirm"].disabled = true;
    try {
      const res = await api("/api/card-recipes", {
        method: "POST",
        body: { name, look: lookPayload() },
      });
      state.recipes = res.recipes || [];
      if (res.recipe) {
        state.activeRecipeId = res.recipe.id;
        renderCardRecipes();
        renderCardLooks();
        persist();
        syncModalClass();
        el["card-save-dialog"].close();
        toast(res.recipe.overwritten ? `Updated card look “${res.recipe.name}”.` : `Saved card look “${res.recipe.name}”.`);
      }
    } catch (err) {
      el["card-save-error"].textContent = err.message || "Could not save that card look.";
      el["card-save-error"].hidden = false;
    } finally {
      el["card-save-confirm"].disabled = false;
    }
  }

  function setCardRenderProgress(progress, stage) {
    const pct = Math.round(clamp(Number(progress) || 0, 0, 1) * 100);
    el["card-render-stage"].textContent = stage || "Rendering card";
    el["card-render-percent"].textContent = `${pct}%`;
    el["card-render-bar"].style.width = `${pct}%`;
  }

  async function renderCard() {
    if (!state.logo || state.rendering) return;
    const logoReq = currentLogoRequest();
    if (!logoReq) return;
    const look = lookPayload();
    const resolution = state.resolution;
    state.rendering = true;
    updateRenderUI();
    el["card-render-progress"].hidden = false;
    setCardRenderProgress(0, "Queueing card render");
    let jobId = null;
    try {
      const res = await api("/api/card/render", {
        method: "POST",
        body: { ...logoReq, look, resolution },
      });
      jobId = res.job_id || null;
      let result = res.result || null;
      if (!result) {
        if (!jobId) throw new Error("The server did not return a render job.");
        while (true) {
          await sleep(160);
          const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
          if (job.status === "done") {
            result = job.result;
            break;
          }
          if (job.status === "error") throw new Error(job.message || "Card render failed.");
          setCardRenderProgress(job.progress ?? 0, job.stage || "Rendering card");
        }
      }
      if (!result) throw new Error("The render finished without a file.");
      setCardRenderProgress(1, "Done");
      openCardResult(result, jobId);
    } catch (err) {
      toast(err.message || "Card render failed.", true);
      if (state.logo && state.hasPreview && !state.loading) setStatus("ready", "Live preview");
      else if (state.logo && !state.hasPreview) setStatus("error", "Render failed");
    } finally {
      state.rendering = false;
      updateRenderUI();
      setTimeout(() => {
        if (!state.rendering) el["card-render-progress"].hidden = true;
      }, 500);
    }
  }

  function openCardResult(result, jobId) {
    const url = `/api/jobs/${encodeURIComponent(jobId)}/file?v=${Date.now()}`;
    const downloadUrl = `/api/jobs/${encodeURIComponent(jobId)}/file?download=true`;
    const transparent = result.bg_spec === "transparent";
    const resLabel = result.resolution === "4k" ? "4K" : "1080p";
    const media = el["card-result-img"].closest(".result-media");
    if (media) media.classList.toggle("is-transparent", transparent);
    el["card-result-img"].src = url;
    el["card-result-img"].alt = `Final ${resLabel} logo card for ${result.logo_name || "logo"}`;
    el["card-result-open"].href = url;
    el["card-result-download"].href = downloadUrl;
    el["card-result-download"].setAttribute("download", result.file_name || `logo_card.${result.format || "png"}`);
    el["card-result-meta"].textContent = `${result.logo_name || "Logo"} · ${resLabel} ${result.width}×${result.height} · ${String(result.format || "").toUpperCase()} · ${formatBytes(result.bytes)} · ${result.bg_spec || ""}`;
    el["card-result-path"].textContent = `${folderName(state.meta && state.meta.output_dir)}/${result.relative_path}`;
    if (!el["card-result-dialog"].open) {
      el["card-result-dialog"].showModal();
      syncModalClass();
      setTimeout(() => el["card-result-close"].focus(), 40);
    }
    setStatus("ready", "Final card saved");
  }

  function bindDialogsAndRender() {
    el["card-save-look"].addEventListener("click", openSaveDialog);
    el["card-reset-look"].addEventListener("click", resetCardLook);
    el["card-render-button"].addEventListener("click", renderCard);

    el["card-save-form"].addEventListener("submit", submitSaveDialog);
    el["card-save-cancel"].addEventListener("click", () => {
      el["card-save-dialog"].close();
      syncModalClass();
    });
    el["card-save-dialog"].addEventListener("close", syncModalClass);
    el["card-save-dialog"].addEventListener("click", (event) => {
      if (event.target === el["card-save-dialog"]) {
        el["card-save-dialog"].close();
        syncModalClass();
      }
    });

    el["card-result-close"].addEventListener("click", () => el["card-result-dialog"].close());
    el["card-result-dialog"].addEventListener("close", () => {
      syncModalClass();
      if (state.logo && state.hasPreview && !state.loading && !state.rendering && !state.previewError) {
        setStatus("ready", "Live preview");
      }
    });
    el["card-result-dialog"].addEventListener("click", (event) => {
      if (event.target === el["card-result-dialog"]) el["card-result-dialog"].close();
    });
  }

  function setupCardObservers() {
    if ("ResizeObserver" in window) {
      new ResizeObserver(() => queueFrameFit()).observe(el["card-stage-viewport"]);
    }
    window.addEventListener("resize", queueFrameFit);
    window.addEventListener("load", queueFrameFit);
    setTimeout(queueFrameFit, 80);
  }

  // ---------------------------------------------------------------------------
  // Boot
  // ---------------------------------------------------------------------------

  async function init() {
    refs();
    if (!el["card-workbench"] || !el["card-look-grid"]) return;
    if (!state.look) state.look = clone(FALLBACK_DEFAULT_LOOK);
    buildStaticControls();
    bindModeSwitch();
    bindLeftRail();
    bindControls();
    bindStage();
    bindDialogsAndRender();
    setupCardObservers();

    let libError = null;
    try {
      state.meta = await api("/api/cards/library");
    } catch (err) {
      libError = err;
      state.meta = {
        available: false,
        collections_dir: "",
        brands: [],
        presets: [],
        default_look: clone(FALLBACK_DEFAULT_LOOK),
        aspects: FALLBACK_ASPECTS,
        recipes: [],
        output_dir: "studio-output",
      };
    }
    state.meta.brands = Array.isArray(state.meta.brands) ? state.meta.brands : [];
    state.meta.presets = Array.isArray(state.meta.presets) ? state.meta.presets : [];
    state.meta.aspects = Array.isArray(state.meta.aspects) && state.meta.aspects.length ? state.meta.aspects : FALLBACK_ASPECTS;
    state.meta.recipes = Array.isArray(state.meta.recipes) ? state.meta.recipes : [];
    state.meta.default_look =
      state.meta.default_look && typeof state.meta.default_look === "object"
        ? state.meta.default_look
        : clone(FALLBACK_DEFAULT_LOOK);

    state.clientId = randomId();
    state.recipes = state.meta.recipes;
    state.mode = modeFromLocation();

    const defaults = defaultLookData();
    state.look = coerceLook(defaults, defaults);
    state.activeRecipeId = null;
    state.resolution = "1080p";
    state.guides = true;
    state.uploads = [];
    state.logo = null;

    const saved = readSavedState();
    let savedLogo = null;
    if (saved) {
      if (saved.look && typeof saved.look === "object") state.look = coerceLook(saved.look, defaults);
      const ui = saved.ui && typeof saved.ui === "object" ? saved.ui : {};
      state.resolution = ui.resolution === "4k" ? "4k" : "1080p";
      state.guides = ui.guides !== false;
      state.activeRecipeId =
        ui.activeRecipeId && state.recipes.some((row) => row.id === ui.activeRecipeId) ? ui.activeRecipeId : null;
      state.libraryOpen = typeof ui.libraryOpen === "string" ? ui.libraryOpen : null;
      if (saved.logo && saved.logo.kind === "ref" && saved.logo.ref) {
        savedLogo = findRefLogo(String(saved.logo.ref));
      } else if (saved.logo && saved.logo.kind === "upload" && saved.logo.token) {
        const token = String(saved.logo.token);
        const entry = {
          token,
          name: saved.logo.name || "Uploaded logo",
          stem: saved.logo.stem || "upload",
          width: saved.logo.width,
          height: saved.logo.height,
          url: saved.logo.url || `/api/cards/uploads/${encodeURIComponent(token)}`,
        };
        state.uploads.push(entry);
        savedLogo = makeUploadLogo(entry);
      }
    }
    state.logo = savedLogo;
    if (savedLogo && savedLogo.kind === "ref" && savedLogo.brandId) state.libraryOpen = savedLogo.brandId;

    renderLibrary();
    if (state.libraryOpen && !visibleBrands().some((brand) => brand.id === state.libraryOpen)) {
      state.libraryOpen = null;
      renderLibrary();
    }
    if (!saved && !state.libraryOpen && visibleBrands().length) {
      state.libraryOpen = visibleBrands()[0].id;
      renderLibrary();
    }

    state.ready = true;
    renderCardLooks();
    renderCardRecipes();
    syncAll();
    if (libError) {
      setStatus("error", "Logo library unavailable");
      const node = el["card-library-status"];
      if (node) {
        node.hidden = false;
        node.textContent = libError.message || "Could not load the logo library.";
      }
    } else if (savedLogo) {
      setStatus("busy", "Rendering card preview…");
    } else {
      setStatus("idle", "Waiting for a logo");
    }
    setMode(state.mode, { updateHash: false });
    fitCardFrame();
    if (savedLogo) requestPreview(0);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
