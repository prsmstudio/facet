/* Facet Studio — local optical workbench.
   Talks only to the local FastAPI process; API keys never reach this file. */
(() => {
  "use strict";

  const STORAGE_KEY = "facet.studio.v1";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  // ---------------------------------------------------------------------------
  // Small helpers
  // ---------------------------------------------------------------------------

  class StaleError extends Error {
    constructor() {
      super("stale");
      this.stale = true;
    }
  }

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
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
  const rgbToHex = (rgb) => {
    const c = Array.isArray(rgb) && rgb.length === 3 ? rgb : [20, 60, 80];
    return "#" + c.map((n) => clamp(Math.round(Number(n) || 0), 0, 255).toString(16).padStart(2, "0")).join("");
  };
  const hexToRgb = (hex) => {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || "").trim());
    if (!m) return null;
    const n = parseInt(m[1], 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  };
  const formatBytes = (bytes) => {
    const n = Number(bytes) || 0;
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
    return `${(n / 1024 / 1024).toFixed(2)} MB`;
  };
  const sanitizeStem = (raw) => {
    const cleaned = String(raw || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-")
      .replace(/^[^a-z0-9]+/, "")
      .slice(0, 48);
    return cleaned || "studio";
  };
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const folderName = (path) => {
    const parts = String(path || "").split(/[\\/]/).filter(Boolean);
    return parts.length ? parts[parts.length - 1] : "studio-output";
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

  // ---------------------------------------------------------------------------
  // Slider definitions — mirrors facet.config.Preset
  // ---------------------------------------------------------------------------

  const CONTROL_GROUPS = {
    cameraPerspective: [
      { key: "pov_x", label: "Horizontal POV", min: -1, max: 1, step: 0.05 },
      { key: "pov_y", label: "Vertical POV", min: -1, max: 1, step: 0.05 },
      { key: "warp_strength", label: "Perspective strength", min: 0, max: 1, step: 0.01 },
    ],
    cameraFlat: [
      { key: "tilt_deg", label: "Tilt", min: -45, max: 45, step: 0.5, unit: "°" },
      { key: "offset_x", label: "Pan horizontally", min: -1200, max: 1200, step: 5, unit: "px" },
      { key: "offset_y", label: "Pan vertically", min: -1200, max: 1200, step: 5, unit: "px" },
    ],
    gridCommon: [
      { key: "landscape_w", label: "Landscape card width", min: 80, max: 640, step: 5, unit: "px" },
      { key: "gap", label: "Gap between cards", min: 0, max: 48, step: 1, unit: "px" },
      { key: "card_radius", label: "Corner radius", min: 0, max: 48, step: 1, unit: "px" },
      {
        key: "priority_cutoff",
        label: "Focal title share",
        min: 0.01,
        max: 1,
        step: 0.01,
        hint: "The best-scored share of titles placed first and promoted into the focal cluster.",
      },
    ],
    gridT2Extra: [
      { key: "portrait_w", label: "Poster width", min: 60, max: 400, step: 5, unit: "px" },
      { key: "col_stagger", label: "Column stagger", min: 0, max: 1, step: 0.01 },
      { key: "random_aspect_chance", label: "Crop variety", min: 0, max: 1, step: 0.01 },
    ],
    focus: [
      { key: "focus_x", label: "Horizontal position", min: 0, max: 1, step: 0.01 },
      { key: "focus_y", label: "Vertical position", min: 0, max: 1, step: 0.01 },
      { key: "focus_radius", label: "Cluster radius", min: 0, max: 1.5, step: 0.01 },
    ],
    dof: [
      { key: "dof_blur_max", label: "Maximum blur", min: 0, max: 40, step: 0.5, unit: "px" },
      { key: "dof_focus_x", label: "Sharp point X", min: 0, max: 1, step: 0.01 },
      { key: "dof_focus_y", label: "Sharp point Y", min: 0, max: 1, step: 0.01 },
      { key: "dof_falloff", label: "Falloff", min: 0.5, max: 4, step: 0.05 },
    ],
    light: [
      { key: "fade_left", label: "Left shade", min: 0, max: 1, step: 0.01 },
      { key: "fade_right", label: "Right light", min: 0, max: 1, step: 0.01 },
    ],
    outputExtra: [
      { key: "jpeg_quality", label: "JPG quality", min: 60, max: 100, step: 1 },
    ],
  };

  const ALL_SPECS = {};
  Object.values(CONTROL_GROUPS).forEach((group) => group.forEach((spec) => (ALL_SPECS[spec.key] = spec)));

  const NUMERIC_KEYS = [
    "fetch_count", "landscape_w", "portrait_w", "gap", "card_radius", "priority_cutoff",
    "col_stagger", "random_aspect_chance", "shuffle_seed",
    "fade_left", "fade_right", "tilt_deg", "offset_x", "offset_y", "pov_x", "pov_y", "warp_strength",
    "focus_x", "focus_y", "focus_radius", "dof_blur_max", "dof_focus_x", "dof_focus_y", "dof_falloff",
    "jpeg_quality",
  ];

  const RHYTHMS = {
    alternating: ["L", "P", "L", "P", "L", "P", "L", "P", "L"],
    "wide-led": ["L", "L", "P", "L", "L", "P", "L", "L", "P"],
    "poster-led": ["P", "L", "P", "P", "L", "P", "P", "L", "P"],
    wide: ["L", "L", "L", "L", "L", "L", "L", "L", "L"],
    poster: ["P", "P", "P", "P", "P", "P", "P", "P", "P"],
    "wide-wide-poster-poster": ["L", "L", "P", "P", "L", "L", "P", "P", "L"],
  };

  // ---------------------------------------------------------------------------
  // State
  // ---------------------------------------------------------------------------

  const state = {
    meta: null,
    preset: null,
    clientId: "studio",
    source: null,
    sourceInput: null,
    sourceType: "company",
    sourceMedia: "all",
    activeCurated: null,
    loading: false,
    sourceError: null,
    sourceProgress: null,
    hasPreview: false,
    previewUrl: null,
    previewMs: null,
    guides: true,
    showGradient: true,
    resolution: "1080p",
    activeLookId: null,
    activeRecipeId: null,
    rendering: false,
    previewError: null,
    previewErrorAt: 0,
    sourceReloading: false,
  };

  let sourceSeq = 0;
  let previewSeq = 0;
  let previewInFlight = false;
  let previewPending = false;
  let previewDebounce = null;
  let previewDebounceTarget = null;
  let searchSeq = 0;
  let searchDebounce = null;

  // Cached DOM references (filled on init)
  const el = {};

  function refs() {
    const ids = [
      "reset-look", "save-look", "source-type", "source-hint", "search-wrap", "source-search",
      "search-results", "curated-wrap", "id-wrap", "source-id-label", "source-id", "load-source",
      "fetch-count", "ranking-opt", "source-ranking", "media-opt", "source-media", "source-status",
      "look-grid", "saved-count", "recipe-list", "stage", "stage-kicker", "stage-title", "guides-toggle",
      "stage-viewport", "stage-frame", "empty-state", "preview-img", "frame-loading", "frame-loading-text",
      "optics-overlay", "optics-svg", "status-dot", "status-text", "stage-stats", "controls-scroll",
      "camera-mode", "camera-perspective-controls", "camera-flat-controls", "camera-hint",
      "arrangement-picker", "arr-common", "arr-t1", "arr-t2", "arr-t2-extra", "stagger-axis", "col-rhythm",
      "shuffle-seed", "reroll-seed", "focus-controls", "dof-controls", "light-controls", "show-gradient",
      "accent-color", "accent-state", "accent-reset", "resolution-picker", "format-picker", "output-extra",
      "output-stem", "stem-suffix", "copy-preset", "render-progress", "render-stage", "render-percent",
      "render-bar", "render-button", "render-dims", "output-note", "save-dialog", "save-form", "look-name",
      "save-error", "save-cancel", "save-confirm", "result-dialog", "result-img", "result-meta",
      "result-path", "result-open", "result-download", "result-close", "toast", "sample-list",
    ];
    ids.forEach((id) => (el[id] = document.getElementById(id)));
  }

  // ---------------------------------------------------------------------------
  // Preset state, persistence and UI messaging
  // ---------------------------------------------------------------------------

  function defaultLook() {
    const looks = (state.meta && state.meta.looks) || [];
    return looks.find((look) => look.id === "t2") || looks[0] || null;
  }

  function defaultPreset() {
    const look = defaultLook();
    return look ? clone(look.preset) : null;
  }

  function coercePreset(raw, defaults) {
    const base = clone(defaults);
    const src = raw && typeof raw === "object" ? raw : {};
    const p = { ...base, ...src };
    p.layout = p.layout === "t1" ? "t1" : "t2";
    p.stagger_axis = p.stagger_axis === "column" ? "column" : "row";
    p.score_mode = p.score_mode === "recency_bonus" ? "recency_bonus" : "sqrt_age";
    p.image_ext = p.image_ext === "png" ? "png" : "jpg";
    p.name = String(p.name || base.name || "studio").trim().slice(0, 80) || "studio";
    p.output_stem = sanitizeStem(p.output_stem || base.output_stem || "studio");
    NUMERIC_KEYS.forEach((key) => {
      const value = Number(p[key]);
      p[key] = Number.isFinite(value) ? value : Number(base[key]) || 0;
    });
    p.fetch_count = clamp(Math.round(p.fetch_count), 4, 120);
    p.shuffle_seed = clamp(Math.round(p.shuffle_seed), 0, 999999);
    p.jpeg_quality = clamp(Math.round(p.jpeg_quality), 60, 100);
    const pattern = Array.isArray(p.col_pattern) ? p.col_pattern : base.col_pattern;
    p.col_pattern = (Array.isArray(pattern) && pattern.length ? pattern : base.col_pattern)
      .slice(0, 24)
      .map((part) => (String(part).trim().toUpperCase() === "P" ? "P" : "L"));
    const rgb = (value, fallback) =>
      Array.isArray(value) && value.length === 3
        ? value.map((n) => clamp(Math.round(Number(n) || 0), 0, 255))
        : fallback.slice();
    p.default_accent = rgb(p.default_accent, base.default_accent || [20, 60, 80]);
    p.accent = Array.isArray(p.accent) && p.accent.length === 3 ? rgb(p.accent, p.default_accent) : null;
    return p;
  }

  function presetPayload() {
    const p = clone(state.preset);
    return {
      name: String(p.name || "studio"),
      layout: p.layout === "t1" ? "t1" : "t2",
      output_stem: sanitizeStem(p.output_stem),
      score_mode: p.score_mode === "recency_bonus" ? "recency_bonus" : "sqrt_age",
      fetch_count: clamp(Math.round(Number(p.fetch_count) || 60), 4, 120),
      landscape_w: clamp(Math.round(Number(p.landscape_w) || 300), 80, 800),
      portrait_w: clamp(Math.round(Number(p.portrait_w) || 200), 60, 500),
      gap: clamp(Math.round(Number(p.gap) || 0), 0, 64),
      card_radius: clamp(Math.round(Number(p.card_radius) || 0), 0, 64),
      priority_cutoff: clamp(Number(p.priority_cutoff) || 0.35, 0.01, 1),
      stagger_axis: p.stagger_axis === "column" ? "column" : "row",
      col_pattern: Array.isArray(p.col_pattern) && p.col_pattern.length ? p.col_pattern : RHYTHMS.alternating,
      col_stagger: clamp(Number(p.col_stagger) || 0, 0, 1),
      random_aspect_chance: clamp(Number(p.random_aspect_chance) || 0, 0, 1),
      shuffle_seed: clamp(Math.round(Number(p.shuffle_seed) || 0), 0, 999999),
      fade_left: clamp(Number(p.fade_left) || 0, 0, 1),
      fade_right: clamp(Number(p.fade_right) || 0, 0, 1),
      tilt_deg: clamp(Number(p.tilt_deg) || 0, -45, 45),
      offset_x: clamp(Number(p.offset_x) || 0, -1200, 1200),
      offset_y: clamp(Number(p.offset_y) || 0, -1200, 1200),
      pov_x: clamp(Number(p.pov_x) || 0, -1, 1),
      pov_y: clamp(Number(p.pov_y) || 0, -1, 1),
      warp_strength: clamp(Number(p.warp_strength) || 0, 0, 1),
      focus_x: clamp(Number(p.focus_x) || 0, 0, 1),
      focus_y: clamp(Number(p.focus_y) || 0, 0, 1),
      focus_radius: clamp(Number(p.focus_radius) || 0, 0, 1.5),
      dof_blur_max: clamp(Number(p.dof_blur_max) || 0, 0, 40),
      dof_focus_x: clamp(Number(p.dof_focus_x) || 0, 0, 1),
      dof_focus_y: clamp(Number(p.dof_focus_y) || 0, 0, 1),
      dof_falloff: clamp(Number(p.dof_falloff) || 1.5, 0.5, 4),
      accent: Array.isArray(p.accent) && p.accent.length === 3 ? p.accent.map((n) => clamp(Math.round(n), 0, 255)) : null,
      default_accent: Array.isArray(p.default_accent) && p.default_accent.length === 3
        ? p.default_accent.map((n) => clamp(Math.round(n), 0, 255))
        : [20, 60, 80],
      image_ext: p.image_ext === "png" ? "png" : "jpg",
      jpeg_quality: clamp(Math.round(Number(p.jpeg_quality) || 95), 60, 100),
    };
  }

  function isFlat() {
    return Number(state.preset.pov_x) === 0 && Number(state.preset.pov_y) === 0;
  }

  let toastTimer = null;
  function toast(message, isError = false) {
    if (!el.toast) return;
    el.toast.textContent = message;
    el.toast.classList.toggle("is-error", Boolean(isError));
    el.toast.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.toast.classList.remove("is-visible"), isError ? 4200 : 2600);
  }

  function persistState() {
    try {
      const payload = {
        v: 1,
        preset: presetPayload(),
        ui: {
          guides: state.guides,
          showGradient: state.showGradient,
          resolution: state.resolution,
          sourceMedia: state.sourceMedia,
          sourceType: state.sourceType,
          activeCurated: state.activeCurated,
          activeLookId: state.activeLookId,
          activeRecipeId: state.activeRecipeId,
        },
      };
      localStorage.setItem(STORAGE_KEY, JSON.stringify(payload));
    } catch (_err) {
      /* storage can be unavailable in private mode — Studio still works */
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

  function markDirty() {
    if (state.activeLookId || state.activeRecipeId) {
      state.activeLookId = null;
      state.activeRecipeId = null;
      renderLooks();
      renderRecipes();
    }
  }

  // ---------------------------------------------------------------------------
  // Slider controls
  // ---------------------------------------------------------------------------

  function sliderHtml(spec) {
    const decimals = decimalsForStep(spec.step);
    const unit = spec.unit ? `<span class="field-unit">${esc(spec.unit)}</span>` : "";
    const hint = spec.hint ? `<p class="field-hint">${esc(spec.hint)}</p>` : "";
    return `<div class="field" data-control="${spec.key}">
      <div class="field-head">
        <label for="ctl-${spec.key}">${esc(spec.label)}</label>
        <span class="field-value">
          <input class="field-num" id="num-${spec.key}" type="number" min="${spec.min}" max="${spec.max}" step="${spec.step}" inputmode="decimal" autocomplete="off" aria-label="${esc(spec.label)} value">
          ${unit}
        </span>
      </div>
      <input class="range" id="ctl-${spec.key}" type="range" min="${spec.min}" max="${spec.max}" step="${spec.step}" value="${formatNum(spec.min, decimals)}" aria-label="${esc(spec.label)}">
      ${hint}
    </div>`;
  }

  function updateFill(range, spec) {
    const ratio = (Number(range.value) - spec.min) / (spec.max - spec.min);
    range.style.setProperty("--fill", `${clamp(ratio, 0, 1) * 100}%`);
  }

  function setControlValue(key, value, activeInput) {
    const spec = ALL_SPECS[key];
    if (!spec) return;
    const decimals = decimalsForStep(spec.step);
    const rounded = roundTo(clamp(Number(value), spec.min, spec.max), decimals);
    const range = document.getElementById(`ctl-${key}`);
    const num = document.getElementById(`num-${key}`);
    if (range) {
      range.value = String(rounded);
      updateFill(range, spec);
    }
    if (num && num !== activeInput) num.value = formatNum(rounded, decimals);
  }

  function setPresetNumber(key, value) {
    const spec = ALL_SPECS[key];
    if (!spec) return;
    const decimals = decimalsForStep(spec.step);
    const rounded = roundTo(clamp(Number(value), spec.min, spec.max), decimals);
    state.preset[key] = rounded;
    return rounded;
  }

  function bindSliderSpecs(root, specs) {
    specs.forEach((spec) => {
      const field = root.querySelector(`.field[data-control="${spec.key}"]`);
      if (!field) return;
      const range = $(".range", field);
      const num = $(".field-num", field);
      const decimals = decimalsForStep(spec.step);

      range.addEventListener("input", () => {
        const rounded = setPresetNumber(spec.key, Number(range.value));
        updateFill(range, spec);
        num.value = formatNum(rounded, decimals);
        onPresetEdited(spec.key);
      });

      num.addEventListener("input", () => {
        const raw = num.value.trim();
        if (!raw || raw === "-" || raw === "." || raw === "-.") return;
        const typed = Number(raw);
        if (!Number.isFinite(typed)) return;
        const rounded = setPresetNumber(spec.key, typed);
        range.value = String(rounded);
        updateFill(range, spec);
        onPresetEdited(spec.key);
      });

      const commitNumber = () => {
        const rounded = setPresetNumber(spec.key, Number(num.value));
        if (!Number.isFinite(rounded)) return;
        num.value = formatNum(rounded, decimals);
        range.value = String(rounded);
        updateFill(range, spec);
        onPresetEdited(spec.key);
      };
      num.addEventListener("change", commitNumber);
      num.addEventListener("blur", () => {
        const current = state.preset[spec.key];
        num.value = formatNum(current, decimals);
      });
    });
  }

  function buildControls() {
    el["camera-perspective-controls"].innerHTML = CONTROL_GROUPS.cameraPerspective.map(sliderHtml).join("");
    el["camera-flat-controls"].innerHTML = CONTROL_GROUPS.cameraFlat.map(sliderHtml).join("");
    el["arr-common"].innerHTML = CONTROL_GROUPS.gridCommon.map(sliderHtml).join("");
    el["arr-t2-extra"].innerHTML = CONTROL_GROUPS.gridT2Extra.map(sliderHtml).join("");
    el["focus-controls"].innerHTML = CONTROL_GROUPS.focus.map(sliderHtml).join("");
    el["dof-controls"].innerHTML = CONTROL_GROUPS.dof.map(sliderHtml).join("");
    el["light-controls"].innerHTML = CONTROL_GROUPS.light.map(sliderHtml).join("");
    el["output-extra"].innerHTML = CONTROL_GROUPS.outputExtra.map(sliderHtml).join("");

    bindSliderSpecs(el["camera-perspective-controls"], CONTROL_GROUPS.cameraPerspective);
    bindSliderSpecs(el["camera-flat-controls"], CONTROL_GROUPS.cameraFlat);
    bindSliderSpecs(el["arr-common"], CONTROL_GROUPS.gridCommon);
    bindSliderSpecs(el["arr-t2-extra"], CONTROL_GROUPS.gridT2Extra);
    bindSliderSpecs(el["focus-controls"], CONTROL_GROUPS.focus);
    bindSliderSpecs(el["dof-controls"], CONTROL_GROUPS.dof);
    bindSliderSpecs(el["light-controls"], CONTROL_GROUPS.light);
    bindSliderSpecs(el["output-extra"], CONTROL_GROUPS.outputExtra);
  }

  function syncAllSliders() {
    Object.keys(ALL_SPECS).forEach((key) => {
      if (state.preset[key] !== undefined) setControlValue(key, state.preset[key]);
    });
  }

  function syncCameraUI() {
    const flat = isFlat();
    $$("button[data-camera]", el["camera-mode"]).forEach((btn) => {
      const active = (btn.dataset.camera === "flat") === flat;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    el["camera-perspective-controls"].hidden = flat;
    el["camera-flat-controls"].hidden = !flat;
    el["camera-hint"].textContent = flat
      ? "The whole grid turns and slides as one flat plane. Tilt rotates the entire frame; pan slides it in pixels at 1080p."
      : "The wall leans into a vanishing point. Perspective strength sets how far it stretches; POV chooses the corner it leans toward.";
  }

  function detectRhythm(pattern) {
    const normalized = (pattern || []).map((p) => String(p).toUpperCase());
    return Object.keys(RHYTHMS).find((key) => RHYTHMS[key].join("") === normalized.join("")) || "";
  }

  function syncRhythmUI() {
    const key = detectRhythm(state.preset.col_pattern);
    el["col-rhythm"].value = key;
    if (!key) el["col-rhythm"].selectedIndex = -1;
  }

  function syncArrangementUI() {
    const layout = state.preset.layout;
    $$("button[data-layout]", el["arrangement-picker"]).forEach((btn) => {
      const active = btn.dataset.layout === layout;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    el["arr-t1"].hidden = layout !== "t1";
    el["arr-t2"].hidden = layout !== "t2";
    el["stagger-axis"].value = state.preset.stagger_axis === "column" ? "column" : "row";
    syncRhythmUI();
  }

  function syncSeedUI() {
    el["shuffle-seed"].value = String(state.preset.shuffle_seed);
  }

  function syncAccentUI() {
    const active = Array.isArray(state.preset.accent) && state.preset.accent.length === 3;
    const colour = active ? state.preset.accent : state.preset.default_accent;
    const hex = rgbToHex(colour);
    el["accent-color"].value = hex;
    el["accent-state"].textContent = active ? `Custom · ${hex.toUpperCase()}` : "Preset default";
  }

  function syncOutputUI() {
    const res = state.resolution === "4k" ? "4k" : "1080p";
    $$("button[data-resolution]", el["resolution-picker"]).forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.resolution === res);
    });
    const ext = state.preset.image_ext === "png" ? "png" : "jpg";
    $$("button[data-format]", el["format-picker"]).forEach((btn) => {
      btn.classList.toggle("is-active", btn.dataset.format === ext);
    });
    const qualityField = el["output-extra"].querySelector('.field[data-control="jpeg_quality"]');
    if (qualityField) qualityField.hidden = ext !== "jpg";
    el["stem-suffix"].textContent = `_${res}.${ext}`;
    el["render-dims"].textContent = `${res === "4k" ? "4K" : "1080p"} · ${ext.toUpperCase()}`;
    el["output-stem"].value = state.preset.output_stem;
    updateOutputNote();
  }

  function updateOutputNote() {
    if (!el["output-note"]) return;
    if (state.rendering) {
      el["output-note"].textContent = "Composing the final frame on this machine…";
      return;
    }
    const res = state.resolution === "4k" ? "4k" : "1080p";
    const ext = state.preset.image_ext === "png" ? "png" : "jpg";
    const stem = sanitizeStem(state.preset.output_stem);
    if (state.source) {
      const folder = folderName(state.meta && state.meta.output_dir);
      el["output-note"].textContent = `Saves to ${folder}/${state.source.slug}/${stem}_${res}.${ext}`;
    } else {
      el["output-note"].textContent = "Silent until a source is ready.";
    }
  }

  function updateRenderButton() {
    const ready = Boolean(state.source) && !state.loading && !state.rendering;
    el["render-button"].disabled = !ready;
    el["render-button"].setAttribute("aria-busy", state.rendering ? "true" : "false");
  }

  function syncSourceOptionsUI() {
    el["fetch-count"].value = String(clamp(Math.round(Number(state.preset.fetch_count) || 60), 4, 120));
    el["source-ranking"].value = state.preset.score_mode === "recency_bonus" ? "recency_bonus" : "sqrt_age";
    el["source-media"].value = state.sourceMedia;
  }

  function syncControlsFromPreset() {
    syncAllSliders();
    syncCameraUI();
    syncArrangementUI();
    syncSeedUI();
    syncAccentUI();
    syncOutputUI();
    syncSourceOptionsUI();
    el["show-gradient"].checked = Boolean(state.showGradient);
    el["guides-toggle"].setAttribute("aria-pressed", state.guides && state.hasPreview ? "true" : "false");
    renderGuides();
    updateRenderButton();
    updateOutputNote();
  }

  // ---------------------------------------------------------------------------
  // Preset edits
  // ---------------------------------------------------------------------------

  function afterPresetEdited(key) {
    markDirty();
    if (key === "output_stem") {
      syncOutputUI();
      persistState();
      return;
    }
    if (key === "image_ext" || key === "jpeg_quality") {
      syncOutputUI();
      persistState();
      return;
    }
    if (key === "pov_x" || key === "pov_y") syncCameraUI();
    persistState();
    if (state.guides) renderGuides();
    schedulePreview(90);
  }

  function onPresetEdited(key) {
    afterPresetEdited(key);
  }

  function applyPreset(preset, { lookId = null, recipeId = null } = {}) {
    state.preset = coercePreset(preset, defaultPreset());
    state.activeLookId = lookId;
    state.activeRecipeId = recipeId;
    syncControlsFromPreset();
    renderLooks();
    renderRecipes();
    persistState();
    if (state.guides) renderGuides();

    const needsReload =
      Boolean(state.source) &&
      (Number(state.source.fetch_count) !== Number(state.preset.fetch_count) ||
        (!isUrlSource(state.source.type) &&
          state.source.score_mode !== state.preset.score_mode));

    if (needsReload) {
      reloadSourceFromInput();
    } else if (state.source) {
      schedulePreview(0);
    }
  }

  // ---------------------------------------------------------------------------
  // Looks, samples, recipes
  // ---------------------------------------------------------------------------

  function lookGlyph(preset) {
    const flat = Number(preset.pov_x) === 0 && Number(preset.pov_y) === 0;
    const open = flat ? "<g>" : '<g transform="rotate(-7 36 21) skewX(-9)">';
    let shapes = "";
    if (preset.layout === "t1") {
      for (let row = 0; row < 2; row++) {
        for (let col = 0; col < 3; col++) {
          shapes += `<rect x="${5 + col * 22}" y="${6 + row * 16}" width="18" height="11" rx="2"/>`;
        }
      }
    } else {
      const widths = [16, 10, 16, 10, 16];
      let x = 4;
      for (let i = 0; i < widths.length; i++) {
        const w = widths[i];
        const tall = w < 14;
        if (tall) {
          shapes += `<rect x="${x}" y="3" width="${w}" height="17" rx="2"/>`;
          shapes += `<rect x="${x + 1.5}" y="22" width="${w - 3}" height="17" rx="2"/>`;
        } else {
          shapes += `<rect x="${x}" y="6" width="${w}" height="10" rx="2"/>`;
          shapes += `<rect x="${x}" y="19" width="${w}" height="14" rx="2"/>`;
        }
        x += w + 2.5;
      }
    }
    return `<svg viewBox="0 0 72 42" aria-hidden="true">${open}${shapes}</g></svg>`;
  }

  function renderLooks() {
    if (!el["look-grid"] || !state.meta) return;
    el["look-grid"].innerHTML = state.meta.looks
      .map((look) => {
        const active = state.activeLookId === look.id;
        return `<button type="button" class="look-card${active ? " is-active" : ""}" data-look="${esc(look.id)}" aria-pressed="${active ? "true" : "false"}" title="${esc(look.note)}">
          <span class="look-glyph">${lookGlyph(look.preset)}</span>
          <span class="look-text"><span class="look-name">${esc(look.label)}</span><span class="look-sub">${esc(look.note)}</span></span>
        </button>`;
      })
      .join("");
  }

  function recipeMeta(preset) {
    const layout = preset.layout === "t1" ? "Wide grid" : "Mixed columns";
    const flat = Number(preset.pov_x) === 0 && Number(preset.pov_y) === 0;
    return `${layout} · ${flat ? "flat tilt" : "angled"}`;
  }

  function renderRecipes() {
    if (!el["recipe-list"] || !state.meta) return;
    const recipes = state.meta.recipes || [];
    el["saved-count"].textContent = recipes.length ? `${recipes.length} saved` : "";
    if (!recipes.length) {
      el["recipe-list"].innerHTML = '<p class="recipe-empty">No saved looks yet. Shape a frame, then Save look — it lands in <code>recipes/</code> as a reusable preset.</p>';
      return;
    }
    el["recipe-list"].innerHTML = recipes
      .map((recipe) => {
        const active = state.activeRecipeId === recipe.id;
        return `<div class="recipe-item${active ? " is-active" : ""}" data-recipe="${esc(recipe.id)}">
          <button type="button" class="recipe-load" data-action="load" title="Load ${esc(recipe.name)}">
            <span class="recipe-name">${esc(recipe.name)}</span>
            <span class="recipe-meta">${esc(recipeMeta(recipe.preset))}</span>
          </button>
          <button type="button" class="recipe-delete" data-action="delete" title="Delete ${esc(recipe.name)}" aria-label="Delete ${esc(recipe.name)}">
            <svg class="icon icon-sm" aria-hidden="true"><use href="#i-trash"></use></svg>
          </button>
        </div>`;
      })
      .join("");
  }

  function renderSamples() {
    if (!el["sample-list"] || !state.meta) return;
    el["sample-list"].innerHTML = state.meta.samples
      .map(
        (sample, index) =>
          `<button type="button" class="sample-btn" data-sample="${index}"><span>${esc(sample.name)}</span><small>${esc(sample.note)}</small></button>`,
      )
      .join("");
  }

  // ---------------------------------------------------------------------------
  // Stage, guides, status
  // ---------------------------------------------------------------------------

  function setStatus(kind, text) {
    const cls = kind === "ready" ? " is-ready" : kind === "busy" ? " is-busy" : kind === "error" ? " is-error" : "";
    el["status-dot"].className = "status-dot" + cls;
    el["status-text"].textContent = text;
  }

  function mediaLabel(media) {
    if (media === "movies") return "Movies only";
    if (media === "tv") return "TV only";
    return "Film & TV";
  }

  function renderStageMeta() {
    if (!state.source) {
      el["stage-kicker"].textContent = "No source yet";
      el["stage-title"].textContent = "Untitled wall";
      el["stage-stats"].textContent = "";
      return;
    }
    const source = state.source;
    const idText = source.ids && source.ids.length ? ` · ${source.ids.join(", ")}` : "";
    el["stage-kicker"].textContent = `${source.type_label}${idText}`;
    el["stage-title"].textContent = source.name;
    renderStageStats();
  }

  function renderStageStats() {
    if (!state.source || !state.meta) return;
    const parts = [`${state.source.title_count} titles`];
    if (sourceInfo(state.source.type).supports_media) {
      parts.push(mediaLabel(state.source.media));
    }
    parts.push(`draft ${state.meta.preview.width}×${state.meta.preview.height}`);
    if (state.hasPreview && state.previewMs !== null && state.previewMs !== undefined) parts.push(`${state.previewMs} ms`);
    el["stage-stats"].textContent = parts.join(" · ");
  }

  function setFrameLoading(show, text) {
    if (!el["frame-loading"]) return;
    el["frame-loading"].hidden = !show;
    if (show) {
      el["frame-loading-text"].textContent = text || "Working…";
      el["frame-loading"].classList.remove("is-error");
    }
  }

  function clearPreview() {
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = null;
    state.hasPreview = false;
    state.previewMs = null;
    el["preview-img"].removeAttribute("src");
    el["preview-img"].hidden = true;
    el["optics-overlay"].hidden = true;
  }

  function guidesSvg() {
    const p = state.preset;
    const W = 1000;
    const H = 562.5;
    const parts = [];
    const label = (x, y, text, anchor = "start") => {
      const clampedX = clamp(x, 12, W - 12);
      const clampedY = clamp(y, 22, H - 12);
      return `<text class="ov-label" x="${clampedX.toFixed(1)}" y="${clampedY.toFixed(1)}" text-anchor="${anchor}">${esc(text)}</text>`;
    };

    // Focal cluster (rx in width units, ry in height units to mirror normalized distance)
    const fx = clamp(Number(p.focus_x), 0, 1) * W;
    const fy = clamp(Number(p.focus_y), 0, 1) * H;
    const rx = Math.max(0, Number(p.focus_radius)) * W;
    const ry = Math.max(0, Number(p.focus_radius)) * H;
    if (rx > 2 && ry > 2) {
      parts.push(`<ellipse class="ov-focal" cx="${fx.toFixed(1)}" cy="${fy.toFixed(1)}" rx="${rx.toFixed(1)}" ry="${ry.toFixed(1)}"/>`);
    }
    parts.push(`<line class="ov-focal" x1="${(fx - 9).toFixed(1)}" y1="${fy.toFixed(1)}" x2="${(fx + 9).toFixed(1)}" y2="${fy.toFixed(1)}"/>`);
    parts.push(`<line class="ov-focal" x1="${fx.toFixed(1)}" y1="${(fy - 9).toFixed(1)}" x2="${fx.toFixed(1)}" y2="${(fy + 9).toFixed(1)}"/>`);
    const focalLabelX = fx + rx + 12 < W - 70 ? fx + rx + 12 : fx - rx - 12;
    parts.push(label(focalLabelX, fy + 4, "FOCAL", focalLabelX < fx ? "end" : "start"));

    // Depth-of-field sharp point
    const dx = clamp(Number(p.dof_focus_x), 0, 1) * W;
    const dy = clamp(Number(p.dof_focus_y), 0, 1) * H;
    parts.push(`<circle class="ov-dof" cx="${dx.toFixed(1)}" cy="${dy.toFixed(1)}" r="12"/>`);
    parts.push(`<circle class="ov-dof-dot" cx="${dx.toFixed(1)}" cy="${dy.toFixed(1)}" r="2.4"/>`);
    parts.push(`<line class="ov-dof" x1="${(dx - 20).toFixed(1)}" y1="${dy.toFixed(1)}" x2="${(dx - 13).toFixed(1)}" y2="${dy.toFixed(1)}"/>`);
    parts.push(`<line class="ov-dof" x1="${(dx + 13).toFixed(1)}" y1="${dy.toFixed(1)}" x2="${(dx + 20).toFixed(1)}" y2="${dy.toFixed(1)}"/>`);
    parts.push(`<line class="ov-dof" x1="${dx.toFixed(1)}" y1="${(dy - 20).toFixed(1)}" x2="${dx.toFixed(1)}" y2="${(dy - 13).toFixed(1)}"/>`);
    parts.push(`<line class="ov-dof" x1="${dx.toFixed(1)}" y1="${(dy + 13).toFixed(1)}" x2="${dx.toFixed(1)}" y2="${(dy + 20).toFixed(1)}"/>`);
    const dofLabelX = dx + 26 < W - 80 ? dx + 26 : dx - 26;
    parts.push(label(dofLabelX, dy - 14, "SHARP", dofLabelX < dx ? "end" : "start"));

    // Camera POV / flat tilt guide
    if (!isFlat()) {
      const px = W / 2 - clamp(Number(p.pov_x), -1, 1) * 0.34 * W;
      const py = H / 2 - clamp(Number(p.pov_y), -1, 1) * 0.30 * H;
      parts.push(`<line class="ov-pov-line" x1="${W / 2}" y1="${H / 2}" x2="${px.toFixed(1)}" y2="${py.toFixed(1)}"/>`);
      parts.push(`<circle class="ov-pov" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="13"/>`);
      parts.push(`<circle class="ov-pov-dot" cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="3"/>`);
      parts.push(`<line class="ov-pov" x1="${(px - 21).toFixed(1)}" y1="${py.toFixed(1)}" x2="${(px - 13).toFixed(1)}" y2="${py.toFixed(1)}"/>`);
      parts.push(`<line class="ov-pov" x1="${(px + 13).toFixed(1)}" y1="${py.toFixed(1)}" x2="${(px + 21).toFixed(1)}" y2="${py.toFixed(1)}"/>`);
      parts.push(`<line class="ov-pov" x1="${px.toFixed(1)}" y1="${(py - 21).toFixed(1)}" x2="${px.toFixed(1)}" y2="${(py - 13).toFixed(1)}"/>`);
      parts.push(`<line class="ov-pov" x1="${px.toFixed(1)}" y1="${(py + 13).toFixed(1)}" x2="${px.toFixed(1)}" y2="${(py + 21).toFixed(1)}"/>`);
      const povLabelX = px + 20 < W - 70 ? px + 20 : px - 20;
      parts.push(label(povLabelX, py - 16, "POV", povLabelX < px ? "end" : "start"));
    } else {
      const rad = (Number(p.tilt_deg) * Math.PI) / 180;
      const len = W * 0.42;
      const cx = W / 2;
      const cy = H / 2;
      const cos = Math.cos(rad);
      const sin = Math.sin(rad);
      parts.push(`<line class="ov-pov-line" x1="${(cx - cos * len).toFixed(1)}" y1="${(cy - sin * len).toFixed(1)}" x2="${(cx + cos * len).toFixed(1)}" y2="${(cy + sin * len).toFixed(1)}"/>`);
      parts.push(`<circle class="ov-pov" cx="${cx}" cy="${cy}" r="10"/>`);
      parts.push(`<circle class="ov-pov-dot" cx="${cx}" cy="${cy}" r="2.6"/>`);
      const tilt = Number(p.tilt_deg);
      const flatText = `TILT ${tilt > 0 ? "+" : ""}${tilt.toFixed(1)}° · PAN ${Math.round(Number(p.offset_x))}, ${Math.round(Number(p.offset_y))}`;
      parts.push(label(cx, H - 22, flatText, "middle"));
    }

    // Delicate frame-safe margin
    parts.push(`<rect class="ov-hair" x="22" y="22" width="${W - 44}" height="${H - 44}" rx="4" fill="none"/>`);
    return parts.join("");
  }

  function renderGuides() {
    if (!el["optics-overlay"]) return;
    const show = Boolean(state.guides && state.hasPreview && state.source);
    el["optics-overlay"].hidden = !show;
    el["guides-toggle"].setAttribute("aria-pressed", show ? "true" : "false");
    if (show) el["optics-svg"].innerHTML = guidesSvg();
    else el["optics-svg"].innerHTML = "";
  }

  function fitFrame() {
    if (!el["stage-viewport"] || !el["stage-frame"]) return;
    if (window.matchMedia("(max-width: 1060px)").matches) {
      el["stage-frame"].style.removeProperty("--frame-w");
      return;
    }
    const rect = el["stage-viewport"].getBoundingClientRect();
    if (rect.width < 10) return;
    const availableH = Math.max(180, rect.height - 14);
    const maxW = Math.min(rect.width - 2, (availableH * 16) / 9);
    el["stage-frame"].style.setProperty("--frame-w", `${Math.floor(Math.max(280, maxW))}px`);
  }

  // ---------------------------------------------------------------------------
  // Source rail
  // ---------------------------------------------------------------------------

  function sourceInfo(type = state.sourceType) {
    return (state.meta && state.meta.source_types.find((row) => row.id === type)) || state.meta.source_types[0];
  }

  function isUrlSource(type = state.sourceType) {
    return sourceInfo(type).input === "url";
  }

  function populateSourceTypes() {
    el["source-type"].innerHTML = state.meta.source_types
      .map((row) => `<option value="${esc(row.id)}">${esc(row.label)}</option>`)
      .join("");
    el["curated-wrap"].innerHTML = (state.meta.curated_options || [])
      .map(
        (option) =>
          `<button type="button" class="curated-option" data-curated="${esc(option.id)}" aria-pressed="false"><span class="curated-name">${esc(option.name)}</span><span class="curated-note">${esc(option.note)}</span></button>`,
      )
      .join("");
  }

  function syncCuratedActive() {
    $$("button[data-curated]", el["curated-wrap"]).forEach((btn) => {
      const active = btn.dataset.curated === state.activeCurated;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function syncSourceTypeUI() {
    const info = sourceInfo();
    el["source-type"].value = info.id;

    const isCurated = info.input === "curated";
    const isUrl = info.input === "url";
    const searchable = Boolean(info.searchable);

    el["source-type"].value = info.id;
    el["search-wrap"].hidden = !searchable;
    el["curated-wrap"].hidden = !isCurated;
    el["id-wrap"].hidden = isCurated;
    el["media-opt"].hidden = !info.supports_media;
    el["ranking-opt"].hidden = isUrl;
    if (searchable) {
      el["source-search"].placeholder = `Search ${info.label.toLowerCase()}…`;
    }

    if (isUrl) {
      el["source-id-label"].textContent = info.label;
      el["source-id"].placeholder = info.placeholder || "https://…";
      el["source-id"].removeAttribute("inputmode");
      el["load-source"].textContent = "Import";
      el["id-wrap"].hidden = false;
    } else {
      el["source-id-label"].textContent = "TMDb ID";
      el["source-id"].placeholder = info.placeholder || "213";
      el["source-id"].setAttribute("inputmode", "numeric");
      el["load-source"].textContent = "Load";
      el["id-wrap"].hidden = isCurated;
    }

    let hint = info.hint || "";
    if (info.id !== "mdblist" && state.meta && state.meta.keys && !state.meta.keys.tmdb) {
      hint = `TMDB_API_KEY is missing from .env. Add it and restart Studio. ${hint}`;
    }
    if (info.id === "mdblist" && state.meta && state.meta.keys && !state.meta.keys.mdblist) {
      hint = `MDBLIST_API_KEY is missing from .env. ${hint}`;
    }
    el["source-hint"].textContent = hint;
    el["source-id"].value = "";
    el["source-search"].value = "";
    hideSearchResults();
    syncCuratedActive();
  }

  function hideSearchResults() {
    if (!el["search-results"]) return;
    el["search-results"].hidden = true;
    el["search-results"].innerHTML = "";
  }

  function renderSourceStatus(progressOverride) {
    if (!el["source-status"]) return;
    const box = el["source-status"];
    if (state.loading) {
      box.hidden = false;
      const progress = progressOverride || state.sourceProgress || { stage: "Reading source", progress: 0.02 };
      const pct = Math.round(clamp(Number(progress.progress) || 0, 0, 1) * 100);
      box.innerHTML = `<div class="source-progress" role="status" aria-live="polite">
        <div class="source-progress-head"><span class="source-progress-title">Preparing source</span><span class="source-progress-pct">${pct}%</span></div>
        <div class="progress-track"><span style="width:${pct}%"></span></div>
        <p class="source-progress-stage">${esc(progress.stage || "Working…")}</p>
      </div>`;
      return;
    }
    if (state.sourceError) {
      box.hidden = false;
      box.innerHTML = `<div class="source-error" role="alert">
        <span class="source-error-title">That source did not load</span>
        <p>${esc(state.sourceError)}</p>
        <button type="button" class="btn btn-outline" id="retry-source"><svg class="icon icon-sm" aria-hidden="true"><use href="#i-reset"></use></svg><span>Try again</span></button>
      </div>`;
      return;
    }
    if (state.source) {
      box.hidden = false;
      const source = state.source;
      const ids = source.ids && source.ids.length ? ` · ${esc(source.ids.join(", "))}` : "";
      const media = source.type === "collection" || source.type === "director" ? "Films only" : mediaLabel(source.media);
      const missing = source.failed_images ? `${source.failed_images} without artwork` : "artwork ready";
      const rows = (source.titles || [])
        .map((row) => `<li><span class="st-name">${esc(row.name)}</span><span class="st-year">${esc(row.year || (row.kind === "tv" ? "TV" : "Film"))}</span></li>`)
        .join("");
      box.innerHTML = `<div class="source-card">
        <span class="source-card-kicker">${esc(source.type_label)}${ids}</span>
        <h3>${esc(source.name)}</h3>
        <div class="source-meta-line"><span>${source.title_count} titles</span><span>${esc(media)}</span><span>${esc(missing)}</span></div>
        <details class="source-titles">
          <summary>Title pool</summary>
          <ul class="source-title-list">${rows || "<li>No titles</li>"}</ul>
        </details>
      </div>`;
      return;
    }
    box.hidden = true;
    box.innerHTML = "";
  }

  function sourcePayloadFor(input) {
    const info = sourceInfo(input.type);
    const type = info.id;
    let ids = [];
    let url = null;
    if (info.input === "url") {
      url = String(input.url || "").trim();
    } else if (type === "curated") {
      ids = [String(input.ids && input.ids[0] ? input.ids[0] : state.activeCurated || "")].filter(Boolean);
    } else {
      ids = (input.ids || []).map((id) => String(id).trim()).filter(Boolean);
    }
    return {
      type,
      ids,
      media: info.supports_media ? state.sourceMedia : "all",
      url,
      fetch_count: clamp(Math.round(Number(state.preset.fetch_count) || 60), 4, 120),
      score_mode: state.preset.score_mode === "recency_bonus" ? "recency_bonus" : "sqrt_age",
    };
  }

  function runSearch(type, q) {
    const seq = ++searchSeq;
    el["search-results"].hidden = false;
    el["search-results"].innerHTML = '<div class="search-empty">Searching TMDb…</div>';
    api(`/api/search?type=${encodeURIComponent(type)}&q=${encodeURIComponent(q)}&limit=8`)
      .then((data) => {
        if (seq !== searchSeq || type !== state.sourceType) return;
        const rows = data.results || [];
        if (!rows.length) {
          el["search-results"].innerHTML =
            '<div class="search-empty">No matches. Try a shorter name or enter the numeric TMDb ID below.</div>';
          el["search-results"].hidden = false;
          return;
        }
        el["search-results"].innerHTML = rows
          .map(
            (row) =>
              `<button type="button" class="search-result" role="option" data-id="${esc(row.id)}" data-name="${esc(row.name)}"><span class="sr-main"><span class="sr-name">${esc(row.name)}</span><span class="sr-sub">${esc(row.subtitle || "")}</span></span><span class="sr-id">#${esc(row.id)}</span></button>`,
          )
          .join("");
        el["search-results"].hidden = false;
      })
      .catch((err) => {
        if (seq !== searchSeq || type !== state.sourceType) return;
        el["search-results"].hidden = false;
        el["search-results"].innerHTML = `<div class="search-empty">${esc(err.message)}</div>`;
      });
  }

  function onSearchInput() {
    const info = sourceInfo();
    if (!info.searchable) return;
    const q = el["source-search"].value.trim();
    clearTimeout(searchDebounce);
    if (q.length < 2 && !(info.id === "genre" && q.length === 0)) {
      searchSeq++;
      hideSearchResults();
      return;
    }
    searchDebounce = setTimeout(() => runSearch(info.id, q), info.id === "genre" && q.length === 0 ? 0 : 280);
  }

  function pollSourceJob(jobId, seq) {
    return (async () => {
      while (true) {
        await sleep(280);
        if (seq !== sourceSeq) throw new StaleError();
        const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
        if (seq !== sourceSeq) throw new StaleError();
        if (job.status === "done") return job.result;
        if (job.status === "error") throw new Error(job.message || "Source preparation failed.");
        state.sourceProgress = {
          stage: job.stage || "Working…",
          progress: typeof job.progress === "number" ? job.progress : 0.05,
        };
        renderSourceStatus();
      }
    })();
  }

  async function loadSource(input) {
    const info = sourceInfo(input.type);
    const seq = ++sourceSeq;
    previewSeq++;
    clearTimeout(previewDebounce);
    previewDebounceTarget = null;
    previewPending = false;

    state.sourceType = info.id;
    el["source-type"].value = info.id;
    state.sourceInput = {
      type: info.id,
      ids: info.input === "url" || info.id === "curated" ? [] : (input.ids || []).map((id) => String(id)),
      url: info.input === "url" ? String(input.url || "").trim() : null,
    };
    if (info.id === "curated" && input.ids && input.ids[0]) state.activeCurated = String(input.ids[0]);

    state.loading = true;
    state.sourceError = null;
    state.sourceProgress = { stage: "Reading source", progress: 0.02 };
    syncCuratedActive();
    renderSourceStatus();
    setFrameLoading(true, "Fetching titles and artwork…");
    el["stage-frame"].classList.remove("is-refreshing");
    setStatus("busy", "Preparing source…");
    updateRenderButton();
    updateOutputNote();
    persistState();

    try {
      const payload = sourcePayloadFor(state.sourceInput);
      const res = await api("/api/source", { method: "POST", body: payload });
      let source = res.source;
      if (!source) source = await pollSourceJob(res.job_id, seq);
      if (seq !== sourceSeq) return;

      state.source = source;
      state.loading = false;
      state.sourceError = null;
      state.sourceProgress = null;
      state.sourceMedia = source.media || "all";
      el["source-media"].value = state.sourceMedia;

      clearPreview();
      el["stage-frame"].classList.remove("has-image", "is-refreshing");
      el["stage-frame"].classList.add("is-empty");
      el["empty-state"].hidden = true;
      setFrameLoading(true, "Rendering first draft…");
      renderSourceStatus();
      renderStageMeta();
      renderGuides();
      syncControlsFromPreset();
      clearTimeout(previewDebounce);
      previewDebounce = null;
      previewDebounceTarget = null;
      setStatus("busy", "Rendering first draft…");
      requestPreview();
    } catch (err) {
      if (seq !== sourceSeq || err.stale) return;
      state.loading = false;
      state.sourceError = err.message || "Could not prepare that source.";
      state.sourceProgress = null;
      renderSourceStatus();
      setFrameLoading(false);
      el["stage-frame"].classList.remove("is-refreshing");
      if (state.source) {
        setStatus("error", "Source failed — still showing the previous source");
        if (state.guides) renderGuides();
      } else {
        setStatus("error", "Source failed");
      }
      toast(state.sourceError, true);
    } finally {
      if (seq === sourceSeq) {
        state.loading = false;
        if (!state.sourceError) renderSourceStatus();
        updateRenderButton();
        updateOutputNote();
      }
    }
  }

  function reloadSourceFromInput() {
    if (!state.sourceInput) return;
    loadSource(clone(state.sourceInput));
  }

  // ---------------------------------------------------------------------------
  // Live preview
  // ---------------------------------------------------------------------------

  function schedulePreview(delay = 100) {
    if (!state.source) return;
    previewDebounceTarget = state.source.token;
    clearTimeout(previewDebounce);
    previewDebounce = setTimeout(() => {
      previewDebounce = null;
      if (!state.source || state.source.token !== previewDebounceTarget) return;
      requestPreview();
    }, delay);
  }

  async function requestPreview() {
    if (!state.source) return;
    if (previewInFlight) {
      previewPending = true;
      return;
    }
    clearTimeout(previewDebounce);
    previewDebounce = null;
    previewInFlight = true;
    previewPending = false;

    const seq = ++previewSeq;
    const token = state.source.token;
    const changed = () => seq !== previewSeq || !state.source || state.source.token !== token;

    if (!state.hasPreview) setFrameLoading(true, "Rendering first draft…");
    else el["stage-frame"].classList.add("is-refreshing");
    setStatus("busy", state.hasPreview ? "Tuning preview…" : "Rendering first draft…");

    try {
      const payload = {
        source_token: token,
        client_id: state.clientId,
        seq,
        preset: presetPayload(),
        show_gradient: state.showGradient,
      };
      let res;
      try {
        res = await fetch("/api/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
      } catch (_err) {
        throw new Error("Could not reach the local Studio server. Is facet studio still running?");
      }
      if (changed()) return;
      if (res.status === 409) return;
      if (!res.ok) {
        const info = await readError(res);
        if (res.status === 404 && /expired/i.test(info.message)) {
          if (!state.sourceReloading && state.sourceInput) {
            state.sourceReloading = true;
            toast("Source cache expired — reloading artwork.");
            loadSource(clone(state.sourceInput)).finally(() => (state.sourceReloading = false));
          }
          return;
        }
        throw new Error(info.message);
      }
      const blob = await res.blob();
      if (changed()) return;
      const ms = res.headers.get("X-Preview-Ms");
      const url = URL.createObjectURL(blob);
      const previous = state.previewUrl;
      state.previewUrl = url;
      state.hasPreview = true;
      state.previewMs = ms !== null && ms !== "" ? Number(ms) : null;
      el["preview-img"].src = url;
      el["preview-img"].hidden = false;
      if (previous) URL.revokeObjectURL(previous);
      el["empty-state"].hidden = true;
      el["stage-frame"].classList.remove("is-empty", "is-refreshing");
      el["stage-frame"].classList.add("has-image");
      setFrameLoading(false);
      state.previewError = null;
      setStatus("ready", "Live preview");
      renderStageMeta();
      renderGuides();
      updateOutputNote();
    } catch (err) {
      if (changed()) return;
      const message = err.message || "Preview failed";
      state.previewError = message;
      if (!state.hasPreview) {
        setFrameLoading(true, "Preview failed. Adjust a control or reload the source.");
        el["frame-loading"].classList.add("is-error");
      } else {
        el["stage-frame"].classList.remove("is-refreshing");
      }
      setStatus("error", "Preview failed");
      if (Date.now() - state.previewErrorAt > 3500) {
        state.previewErrorAt = Date.now();
        toast(message, true);
      }
    } finally {
      previewInFlight = false;
      if (previewPending) {
        previewPending = false;
        if (state.source && !state.loading) {
          requestPreview();
          return;
        }
      }
      if (seq === previewSeq && state.hasPreview && !state.loading) {
        el["stage-frame"].classList.remove("is-refreshing");
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Final render
  // ---------------------------------------------------------------------------

  function setRenderProgress(progress, stage) {
    const pct = Math.round(clamp(Number(progress) || 0, 0, 1) * 100);
    el["render-stage"].textContent = stage || "Rendering…";
    el["render-percent"].textContent = `${pct}%`;
    el["render-bar"].style.width = `${pct}%`;
  }

  async function renderFinal() {
    if (!state.source || state.loading || state.rendering) return;
    state.rendering = true;
    updateRenderButton();
    updateOutputNote();
    el["render-progress"].hidden = false;
    setRenderProgress(0, "Queueing render");
    let jobId = null;
    try {
      const res = await api("/api/render", {
        method: "POST",
        body: {
          source_token: state.source.token,
          preset: presetPayload(),
          show_gradient: state.showGradient,
          resolution: state.resolution,
        },
      });
      jobId = res.job_id || null;
      let result = res.result || null;
      if (!result) {
        if (!jobId) throw new Error("The server did not return a render job.");
        while (true) {
          await sleep(260);
          const job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
          if (job.status === "done") {
            result = job.result;
            break;
          }
          if (job.status === "error") throw new Error(job.message || "Render failed.");
          setRenderProgress(job.progress ?? 0, job.stage || "Rendering");
        }
      }
      if (!result) throw new Error("Render finished without a file.");
      setRenderProgress(1, "Done");
      openResult(result, jobId);
    } catch (err) {
      if (err.status === 404 && /expired/i.test(err.message || "") && state.sourceInput && !state.sourceReloading) {
        state.sourceReloading = true;
        toast("Source cache expired — reloading artwork. Try Render again.");
        loadSource(clone(state.sourceInput)).finally(() => (state.sourceReloading = false));
      } else {
        toast(err.message || "Render failed.", true);
      }
      setStatus("error", "Render failed");
    } finally {
      state.rendering = false;
      updateRenderButton();
      updateOutputNote();
      setTimeout(() => {
        if (!state.rendering) el["render-progress"].hidden = true;
      }, 450);
    }
  }

  function openResult(result, jobId) {
    const url = `/api/jobs/${encodeURIComponent(jobId)}/file?v=${Date.now()}`;
    el["result-img"].src = url;
    el["result-img"].alt = `Final ${result.resolution === "4k" ? "4K" : "1080p"} backdrop for ${result.source_name}`;
    el["result-open"].href = url;
    el["result-download"].href = `/api/jobs/${encodeURIComponent(jobId)}/file?download=true`;
    el["result-download"].setAttribute("download", result.file_name || "facet.jpg");
    const resLabel = result.resolution === "4k" ? "4K" : "1080p";
    el["result-meta"].textContent = `${result.source_name} · ${resLabel} ${result.width}×${result.height} · ${String(result.format || "").toUpperCase()} · ${formatBytes(result.bytes)}`;
    el["result-path"].textContent = `${folderName(state.meta.output_dir)}/${result.relative_path}`;
    if (!el["result-dialog"].open) {
      el["result-dialog"].showModal();
      syncModalClass();
      setTimeout(() => el["result-close"].focus(), 40);
    }
    setStatus("ready", "Final render saved");
  }

  function syncModalClass() {
    const open = Boolean((el["save-dialog"] && el["save-dialog"].open) || (el["result-dialog"] && el["result-dialog"].open));
    document.body.classList.toggle("is-modal-open", open);
  }

  // ---------------------------------------------------------------------------
  // Saved looks
  // ---------------------------------------------------------------------------

  async function copyRecipeJson() {
    const text = JSON.stringify(presetPayload(), null, 2);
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
    toast(copied ? "Recipe JSON copied to clipboard." : "Could not copy — use Save look instead.", !copied);
  }

  function openSaveDialog() {
    if (!state.preset) return;
    el["save-error"].hidden = true;
    el["save-error"].textContent = "";
    const active = (state.meta.recipes || []).find((row) => row.id === state.activeRecipeId);
    const builtinName = /^t[12](_flat)?$/i.test(state.preset.name || "");
    el["look-name"].value = active ? active.name : builtinName ? "" : state.preset.name || "";
    if (!el["save-dialog"].open) {
      el["save-dialog"].showModal();
      syncModalClass();
      setTimeout(() => {
        el["look-name"].focus();
        el["look-name"].select();
      }, 30);
    }
  }

  async function submitSaveDialog(event) {
    event.preventDefault();
    const name = el["look-name"].value.trim();
    if (!name) {
      el["save-error"].textContent = "Give this look a name first.";
      el["save-error"].hidden = false;
      el["look-name"].focus();
      return;
    }
    el["save-error"].hidden = true;
    el["save-confirm"].disabled = true;
    try {
      const res = await api("/api/recipes", {
        method: "POST",
        body: { name, preset: presetPayload() },
      });
      state.meta.recipes = res.recipes || [];
      state.activeRecipeId = res.recipe.id;
      state.activeLookId = null;
      state.preset.name = res.recipe.name;
      persistState();
      renderLooks();
      renderRecipes();
      syncModalClass();
      el["save-dialog"].close();
      toast(res.recipe.overwritten ? `Updated look “${res.recipe.name}”.` : `Saved look “${res.recipe.name}”.`);
    } catch (err) {
      el["save-error"].textContent = err.message || "Could not save that look.";
      el["save-error"].hidden = false;
    } finally {
      el["save-confirm"].disabled = false;
    }
  }

  // ---------------------------------------------------------------------------
  // Event wiring
  // ---------------------------------------------------------------------------

  function cancelPendingSourceLoad() {
    if (!state.loading) return;
    sourceSeq++;
    state.loading = false;
    state.sourceProgress = null;
    setFrameLoading(false);
    el["stage-frame"].classList.remove("is-refreshing");
    if (!state.source) {
      setStatus("idle", "Waiting for a source");
    } else if (state.hasPreview) {
      setStatus("ready", "Live preview");
      if (state.guides) renderGuides();
    } else {
      setStatus("idle", "Source ready");
    }
    updateRenderButton();
    updateOutputNote();
  }

  function changeCameraMode(mode) {
    const p = state.preset;
    const flat = isFlat();
    if (mode === "flat" && !flat) {
      p.pov_x = 0;
      p.pov_y = 0;
      p.offset_x = 0;
      p.offset_y = 0;
      if (Number(p.tilt_deg) === 0) p.tilt_deg = -10;
    } else if (mode === "perspective" && flat) {
      p.pov_x = 1;
      p.pov_y = -1;
      if (Number(p.warp_strength) === 0) p.warp_strength = 1;
    } else {
      return;
    }
    ["pov_x", "pov_y", "warp_strength", "tilt_deg", "offset_x", "offset_y"].forEach((key) =>
      setControlValue(key, p[key]),
    );
    markDirty();
    syncCameraUI();
    persistState();
    if (state.guides) renderGuides();
    schedulePreview(40);
  }

  function changeLayout(layout) {
    const p = state.preset;
    if (p.layout === layout) return;
    const previous = p.layout;
    p.layout = layout;
    if (layout === "t2" && previous === "t1" && Number(p.landscape_w) === 400) p.landscape_w = 300;
    if (layout === "t1" && previous === "t2" && Number(p.landscape_w) === 300) p.landscape_w = 400;
    setControlValue("landscape_w", p.landscape_w);
    setControlValue("portrait_w", p.portrait_w);
    markDirty();
    syncArrangementUI();
    renderLooks();
    persistState();
    schedulePreview(40);
  }

  function commitSeed(raw) {
    let value = Math.round(Number(raw));
    if (!Number.isFinite(value)) value = state.preset.shuffle_seed;
    value = clamp(value, 0, 999999);
    el["shuffle-seed"].value = String(value);
    if (state.preset.shuffle_seed === value) return;
    state.preset.shuffle_seed = value;
    markDirty();
    persistState();
    schedulePreview(40);
  }

  function triggerLoad() {
    const info = sourceInfo();
    clearTimeout(searchDebounce);
    hideSearchResults();
    if (info.id === "curated") {
      if (!state.activeCurated) {
        toast("Pick a curated chart first.", true);
        return;
      }
      loadSource({ type: "curated", ids: [state.activeCurated] });
      return;
    }
    if (info.input === "url") {
      const url = el["source-id"].value.trim();
      if (!url) {
        toast(
          info.id === "mdblist" ? "Paste an MDBList URL first." : "Paste a Letterboxd list URL first.",
          true,
        );
        el["source-id"].focus();
        return;
      }
      loadSource({ type: info.id, ids: [], url });
      return;
    }
    const raw = el["source-id"].value.trim();
    const ids = raw.split(/[\s,]+/).filter(Boolean);
    if (!ids.length) {
      toast("Enter a TMDb ID or pick a search result.", true);
      el["source-id"].focus();
      return;
    }
    const bad = ids.find((id) => !/^\d+$/.test(id));
    if (bad) {
      toast(`“${bad}” is not a TMDb ID. Use a numeric ID, or search by name.`, true);
      el["source-id"].focus();
      return;
    }
    loadSource({ type: info.id, ids });
  }

  function loadRecipe(recipe) {
    applyPreset(recipe.preset, { recipeId: recipe.id });
    toast(`Loaded look “${recipe.name}”.`);
  }

  async function removeRecipe(recipe) {
    const ok = window.confirm(`Delete the saved look “${recipe.name}”? This removes recipes/${recipe.id}.json.`);
    if (!ok) return;
    try {
      const res = await api(`/api/recipes/${encodeURIComponent(recipe.id)}`, { method: "DELETE" });
      state.meta.recipes = res.recipes || [];
      if (state.activeRecipeId === recipe.id) state.activeRecipeId = null;
      renderLooks();
      renderRecipes();
      persistState();
      toast(`Deleted look “${recipe.name}”.`);
    } catch (err) {
      toast(err.message || "Could not delete that look.", true);
    }
  }

  function resetLook() {
    if (!state.meta || !state.meta.looks.length) return;
    const look = state.meta.looks.find((row) => row.id === "t2") || state.meta.looks[0];
    applyPreset(look.preset, { lookId: look.id });
    toast("Reset to the default look.");
  }

  function bindEvents() {
    // Header -----------------------------------------------------------------
    el["reset-look"].addEventListener("click", resetLook);
    el["save-look"].addEventListener("click", openSaveDialog);

    // Source type & search ---------------------------------------------------
    el["source-type"].addEventListener("change", () => {
      cancelPendingSourceLoad();
      state.sourceType = sourceInfo(el["source-type"].value).id;
      state.sourceError = null;
      state.sourceProgress = null;
      if (!state.loading) renderSourceStatus();
      syncSourceTypeUI();
      persistState();
    });

    el["source-search"].addEventListener("input", onSearchInput);
    el["source-search"].addEventListener("focus", () => {
      const info = sourceInfo();
      if (!info.searchable) return;
      const q = el["source-search"].value.trim();
      if (!q && (info.id === "genre" || info.id === "provider")) runSearch(info.id, "");
    });
    el["source-search"].addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        clearTimeout(searchDebounce);
        searchSeq++;
        hideSearchResults();
      } else if (event.key === "Enter") {
        const first = el["search-results"].querySelector(".search-result");
        if (first) {
          event.preventDefault();
          first.click();
        }
      }
    });
    el["search-results"].addEventListener("click", (event) => {
      const row = event.target.closest(".search-result");
      if (!row) return;
      const id = row.dataset.id;
      const name = row.dataset.name || "";
      el["source-id"].value = id;
      el["source-search"].value = name;
      hideSearchResults();
      loadSource({ type: state.sourceType, ids: [id] });
    });
    document.addEventListener("click", (event) => {
      if (!el["search-wrap"] || el["search-wrap"].hidden) return;
      if (!el["search-wrap"].contains(event.target)) hideSearchResults();
    });

    el["curated-wrap"].addEventListener("click", (event) => {
      const btn = event.target.closest(".curated-option");
      if (!btn) return;
      state.activeCurated = btn.dataset.curated;
      syncCuratedActive();
      persistState();
      loadSource({ type: "curated", ids: [state.activeCurated] });
    });

    el["load-source"].addEventListener("click", triggerLoad);
    el["source-id"].addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        triggerLoad();
      }
    });
    el["source-id"].addEventListener("focus", () => el["source-id"].select());

    el["source-status"].addEventListener("click", (event) => {
      if (event.target.closest("#retry-source")) reloadSourceFromInput();
    });

    // Source shape options ----------------------------------------------------
    el["fetch-count"].addEventListener("change", () => {
      const value = clamp(Math.round(Number(el["fetch-count"].value) || 60), 4, 120);
      el["fetch-count"].value = String(value);
      if (value === Number(state.preset.fetch_count)) return;
      state.preset.fetch_count = value;
      markDirty();
      persistState();
      if (state.sourceInput) reloadSourceFromInput();
    });
    el["fetch-count"].addEventListener("keydown", (event) => {
      if (event.key === "Enter") el["fetch-count"].blur();
    });
    el["source-ranking"].addEventListener("change", () => {
      const value = el["source-ranking"].value === "recency_bonus" ? "recency_bonus" : "sqrt_age";
      if (value === state.preset.score_mode) return;
      state.preset.score_mode = value;
      markDirty();
      persistState();
      if (state.sourceInput && !isUrlSource(state.sourceInput.type)) reloadSourceFromInput();
    });
    el["source-media"].addEventListener("change", () => {
      state.sourceMedia = ["all", "movies", "tv"].includes(el["source-media"].value)
        ? el["source-media"].value
        : "all";
      persistState();
      if (state.sourceInput && sourceInfo(state.sourceInput.type).supports_media) reloadSourceFromInput();
    });

    // Looks and saved recipes ------------------------------------------------
    el["look-grid"].addEventListener("click", (event) => {
      const card = event.target.closest(".look-card");
      if (!card) return;
      const look = state.meta.looks.find((row) => row.id === card.dataset.look);
      if (look) applyPreset(look.preset, { lookId: look.id });
    });

    el["recipe-list"].addEventListener("click", (event) => {
      const action = event.target.closest("[data-action]");
      if (!action) return;
      const item = action.closest(".recipe-item");
      if (!item) return;
      const recipe = (state.meta.recipes || []).find((row) => row.id === item.dataset.recipe);
      if (!recipe) return;
      if (action.dataset.action === "load") loadRecipe(recipe);
      else if (action.dataset.action === "delete") removeRecipe(recipe);
    });

    // Sample chips in empty state --------------------------------------------
    el["sample-list"].addEventListener("click", (event) => {
      const btn = event.target.closest(".sample-btn");
      if (!btn) return;
      const sample = state.meta.samples[Number(btn.dataset.sample)];
      if (!sample) return;
      const info = sourceInfo(sample.type);
      state.sourceType = info.id;
      syncSourceTypeUI();
      el["source-id"].value = (sample.ids || []).join(", ");
      persistState();
      loadSource({ type: sample.type, ids: sample.ids || [] });
    });

    // Camera -----------------------------------------------------------------
    el["camera-mode"].addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-camera]");
      if (btn) changeCameraMode(btn.dataset.camera);
    });

    // Grid -------------------------------------------------------------------
    el["arrangement-picker"].addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-layout]");
      if (btn) changeLayout(btn.dataset.layout);
    });
    el["stagger-axis"].addEventListener("change", () => {
      state.preset.stagger_axis = el["stagger-axis"].value === "column" ? "column" : "row";
      markDirty();
      persistState();
      schedulePreview(40);
    });
    el["col-rhythm"].addEventListener("change", () => {
      const rhythm = RHYTHMS[el["col-rhythm"].value];
      if (!rhythm) return;
      state.preset.col_pattern = rhythm.slice();
      markDirty();
      persistState();
      schedulePreview(40);
    });
    el["shuffle-seed"].addEventListener("change", () => commitSeed(el["shuffle-seed"].value));
    el["shuffle-seed"].addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        commitSeed(el["shuffle-seed"].value);
        el["shuffle-seed"].blur();
      }
    });
    el["reroll-seed"].addEventListener("click", () => {
      const next = Math.floor(Math.random() * 1000000);
      el["shuffle-seed"].value = String(next);
      commitSeed(next);
    });

    // Light ------------------------------------------------------------------
    el["show-gradient"].addEventListener("change", () => {
      state.showGradient = el["show-gradient"].checked;
      persistState();
      schedulePreview(50);
    });
    el["accent-color"].addEventListener("input", () => {
      const rgb = hexToRgb(el["accent-color"].value);
      if (!rgb) return;
      state.preset.accent = rgb;
      markDirty();
      syncAccentUI();
      persistState();
      schedulePreview(60);
    });
    el["accent-reset"].addEventListener("click", () => {
      if (state.preset.accent === null) return;
      state.preset.accent = null;
      markDirty();
      syncAccentUI();
      persistState();
      schedulePreview(60);
    });

    // Output -----------------------------------------------------------------
    el["resolution-picker"].addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-resolution]");
      if (!btn) return;
      state.resolution = btn.dataset.resolution === "4k" ? "4k" : "1080p";
      persistState();
      syncOutputUI();
    });
    el["format-picker"].addEventListener("click", (event) => {
      const btn = event.target.closest("button[data-format]");
      if (!btn) return;
      const ext = btn.dataset.format === "png" ? "png" : "jpg";
      if (ext === state.preset.image_ext) return;
      state.preset.image_ext = ext;
      afterPresetEdited("image_ext");
    });
    el["output-stem"].addEventListener("input", () => {
      const stem = sanitizeStem(el["output-stem"].value);
      if (state.preset.output_stem === stem) return;
      state.preset.output_stem = stem;
      markDirty();
      persistState();
      updateOutputNote();
    });
    el["output-stem"].addEventListener("change", () => {
      const stem = sanitizeStem(el["output-stem"].value);
      el["output-stem"].value = stem;
      if (state.preset.output_stem !== stem) {
        state.preset.output_stem = stem;
        markDirty();
        persistState();
      }
      updateOutputNote();
    });
    el["copy-preset"].addEventListener("click", copyRecipeJson);

    // Stage guides -----------------------------------------------------------
    el["guides-toggle"].addEventListener("click", () => {
      state.guides = !state.guides;
      persistState();
      renderGuides();
    });

    // Render -----------------------------------------------------------------
    el["render-button"].addEventListener("click", renderFinal);

    // Save dialog ------------------------------------------------------------
    el["save-form"].addEventListener("submit", submitSaveDialog);
    el["save-cancel"].addEventListener("click", () => {
      syncModalClass();
      el["save-dialog"].close();
    });
    el["save-dialog"].addEventListener("close", syncModalClass);
    el["save-dialog"].addEventListener("click", (event) => {
      if (event.target === el["save-dialog"]) {
        syncModalClass();
        el["save-dialog"].close();
      }
    });

    // Result dialog ----------------------------------------------------------
    el["result-close"].addEventListener("click", () => el["result-dialog"].close());
    el["result-dialog"].addEventListener("close", () => {
      syncModalClass();
      if (state.hasPreview && !state.loading && !state.rendering && !state.previewError) {
        setStatus("ready", "Live preview");
      }
    });
    el["result-dialog"].addEventListener("click", (event) => {
      if (event.target === el["result-dialog"]) el["result-dialog"].close();
    });
  }

  function setupObservers() {
    if ("ResizeObserver" in window) {
      new ResizeObserver(() => fitFrame()).observe(el["stage-viewport"]);
    }
    window.addEventListener("resize", fitFrame);
    window.addEventListener("load", fitFrame);
    setTimeout(fitFrame, 80);
  }

  // ---------------------------------------------------------------------------
  // Boot
  // ---------------------------------------------------------------------------

  async function init() {
    refs();
    buildControls();
    bindEvents();

    try {
      state.meta = await api("/api/meta");
    } catch (err) {
      setStatus("error", "Studio server unavailable");
      el["source-hint"].textContent = err.message || "Could not reach the local Facet Studio server.";
      toast(err.message || "Could not reach the local Facet Studio server.", true);
      return;
    }

    state.clientId =
      window.crypto && typeof window.crypto.randomUUID === "function"
        ? window.crypto.randomUUID()
        : "c-" + Math.random().toString(36).slice(2) + Date.now().toString(36);

    populateSourceTypes();
    renderSamples();

    const saved = readSavedState();
    const base = defaultPreset();
    state.preset = saved && saved.preset ? coercePreset(saved.preset, base) : clone(base);
    state.sourceType = "company";
    state.activeCurated = null;
    state.activeLookId = defaultLook() ? defaultLook().id : null;
    state.activeRecipeId = null;

    if (saved && saved.ui) {
      const ui = saved.ui;
      state.guides = ui.guides !== false;
      state.showGradient = ui.showGradient !== false;
      state.resolution = ui.resolution === "4k" ? "4k" : "1080p";
      state.sourceMedia = ["all", "movies", "tv"].includes(ui.sourceMedia) ? ui.sourceMedia : "all";
      state.sourceType = sourceInfo(ui.sourceType || "company").id;
      state.activeCurated = String(ui.activeCurated || "");
      state.activeLookId = null;
      state.activeRecipeId = null;
      if (ui.activeLookId && state.meta.looks.some((look) => look.id === ui.activeLookId)) {
        state.activeLookId = ui.activeLookId;
      }
      if (ui.activeRecipeId && (state.meta.recipes || []).some((row) => row.id === ui.activeRecipeId)) {
        state.activeRecipeId = ui.activeRecipeId;
        state.activeLookId = null;
      } else {
        state.activeRecipeId = null;
      }
    }

    renderLooks();
    renderRecipes();
    syncSourceTypeUI();
    syncControlsFromPreset();
    renderStageMeta();
    setStatus("idle", "Waiting for a source");
    setupObservers();
    fitFrame();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
