/* ==========================================================================
   Facet catalog — static gallery logic (no dependencies)
   ========================================================================== */

(() => {
  "use strict";

  const VARIANT_META = {
    t1: { label: "T1", desc: "Landscape grid" },
    t1_flat: { label: "T1 Flat", desc: "Landscape · flat" },
    t2: { label: "T2", desc: "Mixed aspect" },
    t2_flat: { label: "T2 Flat", desc: "Mixed · flat" },
  };
  const VARIANT_ORDER = ["t1", "t1_flat", "t2", "t2_flat"];
  const RES_ORDER = ["4k", "1080p"];
  const RES_LABEL = { "4k": "4K", "1080p": "1080p" };
  const RES_DIMS = { "4k": "3840 × 2160", "1080p": "1920 × 1080" };
  const CATEGORY_META = {
    networks: { label: "Networks", color: "#58b6ff" },
    providers: { label: "Providers", color: "#ff8a5c" },
    companies: { label: "Companies", color: "#e8c468" },
    genres: { label: "Genres", color: "#8ad67a" },
    curated: { label: "Curated", color: "#b69cff" },
    people: { label: "People", color: "#ff7bc1" },
    directors: { label: "Directors", color: "#ffb454" },
    mdblist: { label: "MDBList", color: "#64d8c4" },
    letterboxd: { label: "Letterboxd", color: "#00c853" },
  };
  const FALLBACK_COLORS = ["#58b6ff", "#ff8a5c", "#e8c468", "#8ad67a", "#b69cff", "#64d8c4", "#ff7bc1", "#ffb454", "#00c853"];
  const HERO_INTERVAL = 9000;

  const state = {
    catalog: null,
    items: [],
    filtered: [],
    categories: [],
    variants: [],
    resolutions: [],
    category: "all",
    query: "",
    variant: "t2_flat",
    res: "1080p",
    defaultVariant: "t2_flat",
    defaultRes: "1080p",
    activeKey: null,
    lbList: [],
    lbItem: null,
    lbVariant: null,
    lbRes: null,
    heroItems: [],
    heroIndex: -1,
    heroLayer: 0,
    heroTimer: null,
    toastTimer: null,
    searchTimer: null,
    devUrl: "",
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const numberFmt = new Intl.NumberFormat("en-US");

  const dom = {};

  /* ------------------------------------------------------------------------
     Small helpers
     ------------------------------------------------------------------------ */

  function esc(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatNumber(n) {
    return numberFmt.format(Number(n) || 0);
  }

  function normalize(value) {
    return String(value ?? "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "");
  }

  function keyFor(item) {
    return `${item.category}/${item.id}`;
  }

  function itemByKey(key) {
    return state.items.find((item) => keyFor(item) === key) || null;
  }

  function categoryLabel(category) {
    return CATEGORY_META[category]?.label || category.charAt(0).toUpperCase() + category.slice(1);
  }

  function categoryColor(category) {
    const known = CATEGORY_META[category]?.color;
    if (known) return known;
    let hash = 0;
    for (const ch of String(category)) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
    return FALLBACK_COLORS[hash % FALLBACK_COLORS.length];
  }

  function variantLabel(variant) {
    return (
      VARIANT_META[variant]?.label ||
      String(variant)
        .replace(/[_-]+/g, " ")
        .replace(/\b\w/g, (c) => c.toUpperCase())
    );
  }

  function variantDesc(variant) {
    return VARIANT_META[variant]?.desc || "Custom preset";
  }

  function tmdbMeta(item) {
    if (!item.tmdb_id) return "";
    const media = item.media === "movies" ? " · Movies" : item.media === "tv" ? " · TV" : "";
    return `TMDB ${item.tmdb_id}${media}`;
  }

  /* ------------------------------------------------------------------------
     Asset resolution
     ------------------------------------------------------------------------ */

  function backdropsOf(item) {
    return item?.assets?.backdrops || {};
  }

  function variantsOf(item) {
    const keys = Object.keys(backdropsOf(item));
    return keys.sort((a, b) => {
      const ra = VARIANT_ORDER.indexOf(a);
      const rb = VARIANT_ORDER.indexOf(b);
      return (ra === -1 ? 99 : ra) - (rb === -1 ? 99 : rb) || a.localeCompare(b);
    });
  }

  function variantAvailable(item, variant) {
    const res = backdropsOf(item)[variant];
    return !!res && Object.keys(res).length > 0;
  }

  function resolveRes(item, variant, wanted) {
    const map = backdropsOf(item)[variant];
    if (!map) return null;
    if (map[wanted]) return wanted;
    for (const res of RES_ORDER) {
      if (map[res]) return res;
    }
    const rest = Object.keys(map);
    return rest.length ? rest[0] : null;
  }

  function resolveBackdrop(item, wantedVariant, wantedRes) {
    const variant = variantAvailable(item, wantedVariant) ? wantedVariant : variantsOf(item)[0];
    if (!variant) return null;
    const res = resolveRes(item, variant, wantedRes);
    if (!res) return null;
    return { variant, res, url: backdropsOf(item)[variant][res] };
  }

  function candidateUrls(item, wantedVariant, wantedRes) {
    const out = [];
    const add = (variant, res) => {
      const url = backdropsOf(item)?.[variant]?.[res];
      if (url && !out.includes(url)) out.push(url);
    };
    const primary = resolveBackdrop(item, wantedVariant, wantedRes);
    if (!primary) return out;
    add(primary.variant, primary.res);
    for (const res of RES_ORDER) add(primary.variant, res);
    for (const variant of variantsOf(item)) {
      if (variant === primary.variant) continue;
      const res = resolveRes(item, variant, wantedRes);
      if (res) add(variant, res);
    }
    return out;
  }

  /* ------------------------------------------------------------------------
     Clipboard + toast
     ------------------------------------------------------------------------ */

  async function copyText(text) {
    if (!text) return false;
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (_) {
      /* fall through to legacy path */
    }
    try {
      const area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.top = "-1000px";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      const ok = document.execCommand("copy");
      area.remove();
      return ok;
    } catch (_) {
      return false;
    }
  }

  function toast(message, icon = "check") {
    const el = dom.toast;
    if (!el) return;
    clearTimeout(state.toastTimer);
    el.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-${icon === "check" ? "check" : "copy"}"/></svg><span></span>`;
    el.querySelector("span").textContent = message;
    el.classList.add("is-visible");
    state.toastTimer = setTimeout(() => el.classList.remove("is-visible"), 2400);
  }

  function markCopied(el) {
    if (!el) return;
    clearTimeout(el._copyTimer);
    if (!el.dataset.originalHtml) el.dataset.originalHtml = el.innerHTML;
    const use = el.querySelector("use");
    if (use) use.setAttribute("href", "#i-check");
    const span = el.querySelector("span");
    if (span && el.id !== "hero-random") span.textContent = "Copied!";
    el.classList.add("is-copied");
    el._copyTimer = setTimeout(() => {
      if (el.dataset.originalHtml) {
        el.innerHTML = el.dataset.originalHtml;
        delete el.dataset.originalHtml;
      }
      el.classList.remove("is-copied");
    }, 1900);
  }

  async function copyWithFeedback(text, button, message) {
    const ok = await copyText(text);
    if (ok) {
      toast(message || "Direct link copied");
      markCopied(button);
    } else {
      toast("Clipboard blocked — select and copy the URL manually", "copy");
    }
  }

  /* ------------------------------------------------------------------------
     Header, reveal, keyboard
     ------------------------------------------------------------------------ */

  function setupChrome() {
    const header = dom.header;
    const onScroll = () => header.classList.toggle("is-scrolled", window.scrollY > 24);
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();

    const reveals = $$("[data-reveal]");
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduceMotion || !("IntersectionObserver" in window)) {
      reveals.forEach((el) => el.classList.add("is-visible"));
    } else {
      const observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              observer.unobserve(entry.target);
            }
          });
        },
        { threshold: 0.12, rootMargin: "0px 0px -6% 0px" }
      );
      reveals.forEach((el) => observer.observe(el));
    }

    document.addEventListener("keydown", (e) => {
      const target = e.target;
      const typing =
        target instanceof HTMLElement &&
        (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);

      if (e.key === "/" && !typing && !dom.lightbox.open) {
        e.preventDefault();
        dom.search.focus();
        dom.search.select();
        return;
      }
      if (dom.lightbox.open && !typing) {
        if (e.key === "ArrowLeft") {
          e.preventDefault();
          stepLightbox(-1);
        } else if (e.key === "ArrowRight") {
          e.preventDefault();
          stepLightbox(1);
        }
      }
    });
  }

  /* ------------------------------------------------------------------------
     Hero
     ------------------------------------------------------------------------ */

  function setupHero() {
    const curatedOrder = ["popular", "trending", "top-rated", "upcoming"];
    const curated = state.items
      .filter((item) => item.category === "curated")
      .sort((a, b) => {
        const ra = curatedOrder.indexOf(a.id.toLowerCase());
        const rb = curatedOrder.indexOf(b.id.toLowerCase());
        return (ra === -1 ? 99 : ra) - (rb === -1 ? 99 : rb);
      });
    const rest = state.items.filter((item) => item.category !== "curated");
    const spread = [];
    if (rest.length) {
      const step = Math.max(1, Math.floor(rest.length / 5));
      for (let i = 0; i < rest.length && spread.length < 5; i += step) spread.push(rest[i]);
    }
    const seen = new Set();
    state.heroItems = [...curated, ...spread].filter((item) => {
      const key = keyFor(item);
      if (seen.has(key)) return false;
      if (!resolveBackdrop(item, "t2", "1080p") && !resolveBackdrop(item, "t2_flat", "1080p")) return false;
      seen.add(key);
      return true;
    });
    if (!state.heroItems.length) return;

    showHeroSlide(0);

    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (!reduceMotion && state.heroItems.length > 1) {
      clearInterval(state.heroTimer);
      state.heroTimer = setInterval(() => {
        if (document.hidden || dom.lightbox.open || document.body.classList.contains("is-locked")) return;
        showHeroSlide((state.heroIndex + 1) % state.heroItems.length);
      }, HERO_INTERVAL);
    }

    dom.heroCredit.addEventListener("click", () => {
      const item = state.heroItems[state.heroIndex];
      if (item) openLightbox(item);
    });
  }

  function showHeroSlide(index) {
    const item = state.heroItems[index];
    if (!item) return;
    const art = resolveBackdrop(item, "t2", "1080p") || resolveBackdrop(item, "t2_flat", "1080p");
    if (!art) return;

    state.heroIndex = index;
    state.heroLayer = 1 - state.heroLayer;
    const nextLayer = dom.heroLayers[state.heroLayer];
    const otherLayer = dom.heroLayers[1 - state.heroLayer];
    if (!nextLayer) return;

    nextLayer.style.backgroundImage = `url("${art.url.replace(/"/g, '\\"')}")`;
    otherLayer?.classList.remove("is-active");
    // Force a style flush so the slow zoom restarts on every slide.
    void nextLayer.offsetWidth;
    nextLayer.classList.add("is-active");

    dom.heroCreditName.textContent = item.name;
    dom.heroCreditMeta.textContent = `${categoryLabel(item.category)} · ${variantLabel(art.variant)} ${RES_LABEL[art.res] || art.res}`;
    dom.heroCredit.setAttribute("aria-label", `Open featured collection: ${item.name}`);

    // Preload the following slide.
    const upcoming = state.heroItems[(index + 1) % state.heroItems.length];
    if (upcoming && state.heroItems.length > 1) {
      const nextArt = resolveBackdrop(upcoming, "t2", "1080p") || resolveBackdrop(upcoming, "t2_flat", "1080p");
      if (nextArt) {
        const pre = new Image();
        pre.src = nextArt.url;
      }
    }
  }

  /* ------------------------------------------------------------------------
     Controls: category chips, variant + resolution segmented buttons
     ------------------------------------------------------------------------ */

  function renderCategoryChips() {
    const counts = state.catalog.counts?.by_category || {};
    const chips = [
      `<button class="chip is-active" type="button" data-category="all" aria-pressed="true">
        <span class="chip-dot" style="background: var(--spectrum); box-shadow: none"></span>
        All <span class="chip-count">${formatNumber(state.items.length)}</span>
      </button>`,
      ...state.categories.map((category) => {
        const count = counts[category] ?? state.items.filter((i) => i.category === category).length;
        return `<button class="chip" type="button" data-category="${esc(category)}" aria-pressed="false" style="--cat: ${categoryColor(category)}">
          <span class="chip-dot"></span>
          ${esc(categoryLabel(category))} <span class="chip-count">${formatNumber(count)}</span>
        </button>`;
      }),
    ];
    dom.categoryChips.innerHTML = chips.join("");
  }

  function syncCategoryChips() {
    $$(".chip", dom.categoryChips).forEach((chip) => {
      const active = chip.dataset.category === state.category;
      chip.classList.toggle("is-active", active);
      chip.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderVariantButtons(container, current, disabledFn) {
    container.innerHTML = state.variants
      .map((variant) => {
        const active = variant === current;
        const disabled = disabledFn ? disabledFn(variant) : false;
        return `<button class="seg-btn${active ? " is-active" : ""}" type="button" data-variant="${esc(variant)}"
          aria-pressed="${active}" ${disabled ? "disabled" : ""}>
          <span class="seg-title">${esc(variantLabel(variant))}</span>
          <span class="seg-sub">${esc(variantDesc(variant))}</span>
        </button>`;
      })
      .join("");
  }

  function renderResButtons(container, current, disabledFn) {
    container.innerHTML = state.resolutions
      .map((res) => {
        const active = res === current;
        const disabled = disabledFn ? disabledFn(res) : false;
        return `<button class="seg-btn${active ? " is-active" : ""}" type="button" data-res="${esc(res)}"
          aria-pressed="${active}" ${disabled ? "disabled" : ""}>${esc(RES_LABEL[res] || res.toUpperCase())}</button>`;
      })
      .join("");
  }

  function renderMainControls() {
    renderVariantButtons(dom.variantSeg, state.variant);
    renderResButtons(dom.resSeg, state.res);
  }

  function bindControls() {
    dom.categoryChips.addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      state.category = chip.dataset.category;
      syncCategoryChips();
      applyFilters();
      syncUrl();
    });

    dom.variantSeg.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-variant]");
      if (!btn || btn.disabled) return;
      state.variant = btn.dataset.variant;
      renderMainControls();
      applyFilters();
      syncUrl();
    });

    dom.resSeg.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-res]");
      if (!btn || btn.disabled) return;
      state.res = btn.dataset.res;
      renderMainControls();
      applyFilters();
      syncUrl();
    });

    dom.search.addEventListener("input", () => {
      clearTimeout(state.searchTimer);
      state.searchTimer = setTimeout(() => {
        state.query = dom.search.value;
        applyFilters();
        syncUrl();
      }, 110);
    });

    dom.emptyReset.addEventListener("click", () => {
      state.query = "";
      state.category = "all";
      dom.search.value = "";
      syncCategoryChips();
      applyFilters();
      syncUrl();
    });

    dom.heroRandom.addEventListener("click", () => {
      const pool = state.filtered.length ? state.filtered : state.items;
      const withArt = pool.filter((item) => resolveBackdrop(item, state.variant, state.res));
      if (!withArt.length) return;
      const item = withArt[Math.floor(Math.random() * withArt.length)];
      const art = resolveBackdrop(item, state.variant, state.res);
      if (!art) return;
      copyWithFeedback(art.url, dom.heroRandom, `Copied — ${item.name} · ${variantLabel(art.variant)} ${RES_LABEL[art.res] || art.res}`);
    });

    dom.devCopy.addEventListener("click", () => {
      if (state.devUrl) copyWithFeedback(state.devUrl, dom.devCopy, "Example URL copied");
    });
  }

  /* ------------------------------------------------------------------------
     Filtering + grid rendering
     ------------------------------------------------------------------------ */

  function filteredItems() {
    const query = normalize(state.query).trim();
    const terms = query ? query.split(/\s+/).filter(Boolean) : [];
    return state.items.filter((item) => {
      if (state.category !== "all" && item.category !== state.category) return false;
      if (!terms.length) return true;
      const haystack = normalize(
        [
          item.name,
          item.id,
          item.slug,
          item.category,
          categoryLabel(item.category),
          item.type,
          item.tmdb_id,
          item.media,
        ]
          .filter(Boolean)
          .join(" ")
      );
      return terms.every((term) => haystack.includes(term));
    });
  }

  function applyFilters() {
    state.filtered = filteredItems();
    renderGrid();
    updateResultCount();
    updateDevUrl();
  }

  function updateResultCount() {
    const shown = state.filtered.length;
    const total = state.items.length;
    dom.resultCount.textContent =
      shown === total ? `${formatNumber(shown)} collections` : `${formatNumber(shown)} of ${formatNumber(total)} collections`;
  }

  function renderSkeletons(count = 8) {
    dom.grid.innerHTML = Array.from(
      { length: count },
      () => `<div class="card card-skeleton" aria-hidden="true">
        <div class="sk-media"></div>
        <div class="sk-line"></div>
        <div class="sk-line sk-short"></div>
      </div>`
    ).join("");
    dom.grid.setAttribute("aria-busy", "true");
  }

  function renderGrid() {
    const items = state.filtered;
    dom.grid.setAttribute("aria-busy", "false");
    dom.grid.innerHTML = "";

    if (!items.length) {
      dom.emptyState.hidden = false;
      const where = state.category !== "all" ? ` in ${categoryLabel(state.category)}` : "";
      const what = state.query.trim() ? ` for “${state.query.trim()}”` : "";
      dom.emptyCopy.textContent = `No collections match${what}${where}. Try a shorter search or reset the filters.`;
      return;
    }
    dom.emptyState.hidden = true;

    const fragment = document.createDocumentFragment();
    items.forEach((item, index) => {
      fragment.appendChild(buildCard(item, index));
    });
    dom.grid.appendChild(fragment);
  }

  function buildCard(item, index) {
    const catColor = categoryColor(item.category);
    const art = resolveBackdrop(item, state.variant, state.res);
    const badgeText = art
      ? `${variantLabel(art.variant)} · ${RES_LABEL[art.res] || art.res.toUpperCase()}`
      : "No backdrop";

    const card = document.createElement("article");
    card.className = "card";
    card.dataset.key = keyFor(item);
    card.style.setProperty("--cat", catColor);
    card.style.animationDelay = `${Math.min(index, 11) * 24}ms`;

    const media = document.createElement("button");
    media.type = "button";
    media.className = "card-media";
    media.dataset.open = keyFor(item);
    media.dataset.fallback = item.name;
    media.setAttribute("aria-label", `Open ${item.name}`);

    const img = document.createElement("img");
    img.className = "card-img";
    img.alt = art ? `${item.name} — ${badgeText} backdrop` : item.name;
    img.decoding = "async";
    img.loading = index < 3 ? "eager" : "lazy";

    const badge = document.createElement("span");
    badge.className = "card-badge";
    badge.textContent = badgeText;

    const view = document.createElement("span");
    view.className = "card-view";
    view.innerHTML = `Open <svg class="icon" aria-hidden="true"><use href="#i-arrow-up-right"/></svg>`;

    media.append(img, badge, view);

    const body = document.createElement("div");
    body.className = "card-body";

    const titleRow = document.createElement("div");
    titleRow.className = "card-title-row";
    const title = document.createElement("h3");
    title.className = "card-title";
    title.textContent = item.name;
    const tag = document.createElement("span");
    tag.className = "card-tag";
    tag.textContent = categoryLabel(item.category);
    titleRow.append(title, tag);

    const foot = document.createElement("div");
    foot.className = "card-foot";
    const meta = document.createElement("span");
    meta.className = "card-meta";
    meta.textContent = tmdbMeta(item) || `${categoryLabel(item.category)} collection`;
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "card-copy";
    copyBtn.dataset.copyKey = keyFor(item);
    copyBtn.setAttribute("aria-label", `Copy direct link for ${item.name}`);
    copyBtn.innerHTML = `<svg class="icon" aria-hidden="true"><use href="#i-copy"/></svg><span>Copy link</span>`;
    foot.append(meta, copyBtn);

    body.append(titleRow, foot);
    card.append(media, body);

    attachImageFallback(img, item, state.variant, state.res);
    return card;
  }

  function attachImageFallback(img, item, wantedVariant, wantedRes) {
    const urls = candidateUrls(item, wantedVariant, wantedRes);
    const holder = img.closest(".card-media");
    if (!urls.length) {
      holder?.classList.add("is-missing");
      return;
    }
    let attempt = 0;
    img.addEventListener("load", () => img.classList.add("is-loaded"));
    img.addEventListener("error", () => {
      attempt += 1;
      if (attempt < urls.length) {
        img.src = urls[attempt];
      } else {
        holder?.classList.add("is-missing");
      }
    });
    img.src = urls[0];
  }

  function bindGrid() {
    dom.grid.addEventListener("click", (e) => {
      const copyBtn = e.target.closest("[data-copy-key]");
      if (copyBtn) {
        const item = itemByKey(copyBtn.dataset.copyKey);
        if (!item) return;
        const art = resolveBackdrop(item, state.variant, state.res);
        if (!art) {
          toast("No rendered backdrop for that composition yet", "copy");
          return;
        }
        copyWithFeedback(art.url, copyBtn, `Copied — ${item.name} · ${variantLabel(art.variant)} ${RES_LABEL[art.res] || art.res}`);
        return;
      }
      const openBtn = e.target.closest("[data-open]");
      if (openBtn) {
        const item = itemByKey(openBtn.dataset.open);
        if (item) openLightbox(item);
      }
    });
  }

  /* ------------------------------------------------------------------------
     Developer sample URL
     ------------------------------------------------------------------------ */

  function updateDevUrl() {
    if (!dom.devUrl) return;
    const sample =
      state.items.find((item) => item.id === "popular" && resolveBackdrop(item, state.variant, state.res)) ||
      state.items.find((item) => resolveBackdrop(item, state.variant, state.res)) ||
      state.items[0];
    const art = sample ? resolveBackdrop(sample, state.variant, state.res) : null;
    if (!art) {
      dom.devUrl.textContent = "No backdrop available yet.";
      dom.devUrlMeta.textContent = "";
      state.devUrl = "";
      return;
    }
    state.devUrl = art.url;
    dom.devUrlMeta.textContent = `${variantLabel(art.variant)} · ${RES_LABEL[art.res] || art.res} · ${sample.name}`;

    const base = `${String(state.catalog.base_url || "").replace(/\/+$/, "")}/`;
    dom.devUrl.textContent = "";
    const baseSpan = document.createElement("span");
    baseSpan.className = "u-base";
    const pathSpan = document.createElement("span");
    pathSpan.className = "u-path";
    if (state.catalog.base_url && art.url.startsWith(base)) {
      baseSpan.textContent = base;
      pathSpan.textContent = art.url.slice(base.length);
    } else {
      baseSpan.textContent = "";
      pathSpan.textContent = art.url;
    }
    dom.devUrl.append(baseSpan, pathSpan);
  }

  /* ------------------------------------------------------------------------
     Lightbox
     ------------------------------------------------------------------------ */

  function openLightbox(item) {
    state.activeKey = keyFor(item);
    state.lbList = state.filtered.includes(item) ? state.filtered : state.items;
    state.lbItem = item;
    const art = resolveBackdrop(item, state.variant, state.res);
    state.lbVariant = art?.variant || variantsOf(item)[0] || null;
    state.lbRes = art?.res || (state.lbVariant ? resolveRes(item, state.lbVariant, state.res) : null);

    populateLightbox();
    if (!dom.lightbox.open) {
      dom.lightbox.showModal();
      document.body.classList.add("is-locked");
    }
    dom.lbPanel.scrollTop = 0;
    syncUrl();
  }

  function closeLightbox() {
    if (dom.lightbox.open) dom.lightbox.close();
  }

  function stepLightbox(direction) {
    if (!state.lbItem || state.lbList.length < 2) return;
    const idx = state.lbList.indexOf(state.lbItem);
    const nextIdx = (idx + direction + state.lbList.length) % state.lbList.length;
    const nextItem = state.lbList[nextIdx];
    if (!nextItem) return;
    state.lbItem = nextItem;
    state.activeKey = keyFor(nextItem);
    const art = resolveBackdrop(nextItem, state.variant, state.res);
    state.lbVariant = art?.variant || variantsOf(nextItem)[0] || null;
    state.lbRes = art?.res || (state.lbVariant ? resolveRes(nextItem, state.lbVariant, state.res) : null);
    populateLightbox();
    dom.lbPanel.scrollTop = 0;
    syncUrl();
  }

  function populateLightbox() {
    const item = state.lbItem;
    if (!item) return;
    const catColor = categoryColor(item.category);
    dom.lbShell.style.setProperty("--cat", catColor);

    const idx = state.lbList.indexOf(item);
    dom.lbDot.style.background = catColor;
    dom.lbDot.style.boxShadow = `0 0 0 3px ${catColor}33`;
    dom.lbCategory.textContent = categoryLabel(item.category);
    dom.lbIndex.textContent = `${String(idx + 1).padStart(2, "0")} / ${String(state.lbList.length).padStart(2, "0")}`;
    dom.lbTitle.textContent = item.name;

    // Sub-line: type, TMDB id (if any), external search link.
    dom.lbSub.innerHTML = "";
    const metaBits = [categoryLabel(item.category)];
    const tmdb = tmdbMeta(item);
    if (tmdb) metaBits.push(tmdb);
    if (!tmdb) {
      if (item.category === "curated") metaBits.push("Curated collection");
      else if (item.category === "mdblist") metaBits.push("MDBList collection");
      else if (item.category === "letterboxd") metaBits.push("Letterboxd list");
    }
    metaBits.forEach((text, i) => {
      if (i > 0) {
        const sep = document.createElement("span");
        sep.className = "sep";
        sep.setAttribute("aria-hidden", "true");
        dom.lbSub.appendChild(sep);
      }
      const span = document.createElement("span");
      span.textContent = text;
      dom.lbSub.appendChild(span);
    });
    const sep = document.createElement("span");
    sep.className = "sep";
    sep.setAttribute("aria-hidden", "true");
    dom.lbSub.appendChild(sep);
    const searchLink = document.createElement("a");
    searchLink.href = `https://www.themoviedb.org/search?query=${encodeURIComponent(item.name)}`;
    searchLink.target = "_blank";
    searchLink.rel = "noopener";
    searchLink.innerHTML = `Search on TMDb <svg class="icon icon-sm" aria-hidden="true"><use href="#i-arrow-up-right"/></svg>`;
    dom.lbSub.appendChild(searchLink);

    // Preview state (kept until the new image has loaded).
    const currentUrl = state.lbVariant && state.lbRes ? backdropsOf(item)?.[state.lbVariant]?.[state.lbRes] : null;
    if (currentUrl) {
      dom.lbImgWrap.classList.add("is-loading");
      dom.lbImg.onload = () => {
        dom.lbImgWrap.classList.remove("is-loading");
        dom.lbImg.style.opacity = "";
      };
      dom.lbImg.onerror = () => {
        dom.lbImgWrap.classList.remove("is-loading");
        dom.lbImg.style.opacity = "0";
      };
      dom.lbImg.src = currentUrl;
      dom.lbImg.alt = `${item.name} — ${variantLabel(state.lbVariant)} composition at ${RES_LABEL[state.lbRes] || state.lbRes}`;
    }
    dom.lbCaption.textContent = state.lbVariant
      ? `${variantLabel(state.lbVariant)} · ${RES_LABEL[state.lbRes] || state.lbRes} · ${RES_DIMS[state.lbRes] || ""}`.trim()
      : "No backdrop available";

    // Control states
    renderVariantButtons(dom.lbVariantSeg, state.lbVariant, (variant) => !variantAvailable(item, variant));
    renderResButtons(dom.lbResSeg, state.lbRes, (res) => !backdropsOf(item)?.[state.lbVariant]?.[res]);

    // URL block
    dom.lbUrl.textContent = currentUrl || "No backdrop available for this composition.";
    if (currentUrl) {
      dom.lbCopy.disabled = false;
      dom.lbCopy.classList.remove("is-disabled");
      dom.lbOpen.href = currentUrl;
      dom.lbOpen.classList.remove("is-disabled");
      dom.lbOpen.setAttribute("aria-disabled", "false");
      dom.lbOpen.removeAttribute("tabindex");
    } else {
      dom.lbCopy.disabled = true;
      dom.lbOpen.removeAttribute("href");
      dom.lbOpen.setAttribute("aria-disabled", "true");
      dom.lbOpen.tabIndex = -1;
    }

    populateAllLinks(item);
    populateExtraAssets(item);

    dom.lbPrev.disabled = state.lbList.length < 2;
    dom.lbNext.disabled = state.lbList.length < 2;
  }

  function populateAllLinks(item) {
    const details = dom.lbAllLinks;
    const wasOpen = details.open;
    dom.lbLinks.innerHTML = "";
    let count = 0;

    const variants = state.variants.filter((v) => variantAvailable(item, v));
    variants.forEach((variant) => {
      RES_ORDER.forEach((res) => {
        const url = backdropsOf(item)?.[variant]?.[res];
        if (!url) return;
        count += 1;
        dom.lbLinks.appendChild(buildAssetRow(`${variantLabel(variant)} · ${RES_LABEL[res] || res}`, url, { icon: "i-image" }));
      });
    });

    // Include any custom variants not present in the global order.
    variantsOf(item).forEach((variant) => {
      if (state.variants.includes(variant)) return;
      for (const res of Object.keys(backdropsOf(item)[variant] || {})) {
        const url = backdropsOf(item)[variant][res];
        count += 1;
        dom.lbLinks.appendChild(buildAssetRow(`${variantLabel(variant)} · ${res}`, url, { icon: "i-image" }));
      }
    });

    const hint = dom.lbAllLinks.querySelector(".summary-hint");
    if (hint) hint.textContent = `${count} link${count === 1 ? "" : "s"}`;
    details.open = wasOpen;
  }

  function populateExtraAssets(item) {
    const extra = dom.lbExtra;
    const groups = dom.lbAssets;
    const wasOpen = extra.open;
    groups.innerHTML = "";

    const logos = item.assets?.logos || {};
    const cards = item.assets?.cards || {};
    const sections = [];
    for (const [variant, files] of Object.entries(logos)) {
      if (Array.isArray(files) && files.length) {
        sections.push({ title: `Logos · ${variant}`, files, cover: false });
      }
    }
    for (const [variant, files] of Object.entries(cards)) {
      if (Array.isArray(files) && files.length) {
        sections.push({ title: `Cards · ${variant}`, files, cover: true });
      }
    }

    if (!sections.length) {
      extra.hidden = true;
      extra.open = false;
      return;
    }
    extra.hidden = false;
    const fileCount = sections.reduce((sum, s) => sum + s.files.length, 0);
    const hint = extra.querySelector(".summary-hint");
    if (hint) hint.textContent = `${fileCount} file${fileCount === 1 ? "" : "s"}`;

    sections.forEach((section) => {
      const group = document.createElement("div");
      group.className = "asset-group";
      const title = document.createElement("p");
      title.className = "asset-group-title";
      title.textContent = section.title;
      group.appendChild(title);
      section.files.forEach((url) => {
        group.appendChild(buildAssetRow(fileName(url), url, { thumb: url, cover: section.cover, icon: "i-image" }));
      });
      groups.appendChild(group);
    });
    extra.open = wasOpen;
  }

  function fileName(url) {
    const clean = String(url).split("?")[0].split("#")[0];
    const parts = clean.split("/");
    return parts[parts.length - 1] || clean;
  }

  function buildAssetRow(name, url, options = {}) {
    const row = document.createElement("div");
    row.className = "lb-link-row";

    if (options.thumb) {
      const thumb = document.createElement("span");
      thumb.className = `asset-thumb${options.cover ? " is-cover" : ""}`;
      const img = document.createElement("img");
      img.src = options.thumb;
      img.alt = "";
      img.loading = "lazy";
      img.decoding = "async";
      img.addEventListener("error", () => {
        thumb.innerHTML = `<svg class="icon icon-sm" aria-hidden="true"><use href="#${options.icon || "i-image"}"/></svg>`;
      });
      thumb.appendChild(img);
      row.appendChild(thumb);
    }

    const label = document.createElement("span");
    label.className = options.thumb ? "asset-name" : "lb-link-name";
    label.textContent = name;
    row.appendChild(label);

    if (!options.thumb) {
      const urlText = document.createElement("span");
      urlText.className = "lb-link-url";
      urlText.textContent = url;
      row.appendChild(urlText);
    }

    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "icon-btn";
    copyBtn.setAttribute("aria-label", `Copy link: ${name}`);
    copyBtn.title = "Copy URL";
    copyBtn.innerHTML = `<svg class="icon icon-sm" aria-hidden="true"><use href="#i-copy"/></svg>`;
    copyBtn.addEventListener("click", () => copyWithFeedback(url, copyBtn, `Copied — ${name}`));
    row.appendChild(copyBtn);

    const openLink = document.createElement("a");
    openLink.className = "icon-btn";
    openLink.href = url;
    openLink.target = "_blank";
    openLink.rel = "noopener";
    openLink.setAttribute("aria-label", `Open ${name} in a new tab`);
    openLink.title = "Open";
    openLink.innerHTML = `<svg class="icon icon-sm" aria-hidden="true"><use href="#i-arrow-up-right"/></svg>`;
    row.appendChild(openLink);

    return row;
  }

  function bindLightbox() {
    dom.lbClose.addEventListener("click", closeLightbox);
    dom.lbPrev.addEventListener("click", () => stepLightbox(-1));
    dom.lbNext.addEventListener("click", () => stepLightbox(1));

    dom.lightbox.addEventListener("click", (e) => {
      if (e.target === dom.lightbox) closeLightbox();
    });

    dom.lightbox.addEventListener("close", () => {
      document.body.classList.remove("is-locked");
      state.lbItem = null;
      state.activeKey = null;
      syncUrl();
    });

    dom.lbVariantSeg.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-variant]");
      if (!btn || btn.disabled || !state.lbItem) return;
      state.lbVariant = btn.dataset.variant;
      if (!backdropsOf(state.lbItem)?.[state.lbVariant]?.[state.lbRes]) {
        state.lbRes = resolveRes(state.lbItem, state.lbVariant, state.res);
      }
      populateLightbox();
    });

    dom.lbResSeg.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-res]");
      if (!btn || btn.disabled || !state.lbItem) return;
      state.lbRes = btn.dataset.res;
      populateLightbox();
    });

    dom.lbCopy.addEventListener("click", () => {
      const url = state.lbItem ? backdropsOf(state.lbItem)?.[state.lbVariant]?.[state.lbRes] : null;
      if (url) copyWithFeedback(url, dom.lbCopy, `Copied — ${state.lbItem.name}`);
    });

    window.addEventListener("hashchange", () => {
      const hash = location.hash;
      if (hash.startsWith("#item/")) {
        openFromHash();
      } else if (dom.lightbox.open) {
        closeLightbox();
      }
    });
  }

  function openFromHash() {
    const raw = location.hash.slice("#item/".length);
    const parts = raw.split("/");
    if (parts.length < 2) return;
    let category;
    let id;
    try {
      category = decodeURIComponent(parts[0]);
      id = decodeURIComponent(parts.slice(1).join("/"));
    } catch (_) {
      return;
    }
    const item = state.items.find((i) => i.category === category && i.id === id);
    if (item) openLightbox(item);
  }

  /* ------------------------------------------------------------------------
     URL state
     ------------------------------------------------------------------------ */

  function syncUrl() {
    const params = new URLSearchParams();
    if (state.variant !== state.defaultVariant) params.set("v", state.variant);
    if (state.res !== state.defaultRes) params.set("r", state.res);
    if (state.category !== "all") params.set("c", state.category);
    const query = state.query.trim();
    if (query) params.set("q", query);
    const qs = params.toString();
    const hash = state.lbItem && dom.lightbox.open ? `#item/${encodeURIComponent(state.lbItem.category)}/${encodeURIComponent(state.lbItem.id)}` : "";
    try {
      history.replaceState(null, "", `${location.pathname}${qs ? `?${qs}` : ""}${hash}`);
    } catch (_) {
      /* history can be unavailable on file:// in some browsers */
    }
  }

  function restoreStateFromUrl() {
    const params = new URLSearchParams(location.search);
    const v = params.get("v");
    const r = params.get("r");
    const c = params.get("c");
    const q = params.get("q");
    if (v && state.variants.includes(v)) state.variant = v;
    if (r && state.resolutions.includes(r)) state.res = r;
    if (c && state.categories.includes(c)) state.category = c;
    if (q) {
      state.query = q;
      dom.search.value = q;
    }
    dom.search.value = state.query;
    syncCategoryChips();
    renderMainControls();
  }

  /* ------------------------------------------------------------------------
     Catalog bootstrap
     ------------------------------------------------------------------------ */

  function computeFacets(data) {
    const items = data.items;
    const categoryCounts = data.counts?.by_category || {};
    const categories = [];
    Object.keys(categoryCounts).forEach((cat) => {
      if (categoryCounts[cat] > 0 && !categories.includes(cat)) categories.push(cat);
    });
    items.forEach((item) => {
      if (!categories.includes(item.category)) categories.push(item.category);
    });
    // Keep catalog category order, then extras alphabetically.
    const extras = categories.filter((c) => !(c in categoryCounts)).sort();
    state.categories = [...categories.filter((c) => c in categoryCounts), ...extras];

    const presentVariants = new Set();
    const presentRes = new Set();
    items.forEach((item) => {
      for (const variant of Object.keys(backdropsOf(item) || {})) {
        presentVariants.add(variant);
        Object.keys(backdropsOf(item)[variant] || {}).forEach((res) => presentRes.add(res));
      }
    });

    const on = Array.from(presentVariants);
    const ordered = VARIANT_ORDER.filter((v) => presentVariants.has(v));
    const extrasV = on.filter((v) => !VARIANT_ORDER.includes(v)).sort();
    state.variants = [...ordered, ...extrasV];

    const listedRes = RES_ORDER.filter((r) => presentRes.has(r));
    const extraRes = Array.from(presentRes).filter((r) => !RES_ORDER.includes(r)).sort();
    state.resolutions = [...listedRes, ...extraRes];

    state.defaultVariant = state.variants.includes("t2_flat") ? "t2_flat" : state.variants[0] || "t2_flat";
    state.defaultRes = state.resolutions.includes("1080p") ? "1080p" : state.resolutions[0] || "1080p";
    state.variant = state.defaultVariant;
    state.res = state.defaultRes;
  }

  function setupCatalog(data) {
    state.catalog = data;
    state.items = data.items.filter((item) => item && item.assets);
    computeFacets(data);

    const counts = data.counts || {};
    const variantsCount = state.variants.length;
    const resCount = state.resolutions.length;
    if (dom.statItems) dom.statItems.textContent = formatNumber(counts.items ?? state.items.length);
    if (dom.statBackdrops) dom.statBackdrops.textContent = formatNumber(counts.backdrops ?? 0);
    if (dom.statVariants) dom.statVariants.textContent = String(variantsCount);
    if (dom.statResolutions) dom.statResolutions.textContent = String(resCount);
    if (dom.footerMeta) {
      const date = data.generated_at ? String(data.generated_at).slice(0, 10) : "";
      dom.footerMeta.textContent = `Catalog · ${formatNumber(state.items.length)} collections${date ? ` · updated ${date}` : ""}`;
    }

    renderCategoryChips();
    renderMainControls();
    restoreStateFromUrl();
    applyFilters();
    setupHero();

    const hash = location.hash;
    if (hash.startsWith("#item/")) openFromHash();

    if (state.items.length) {
      document.documentElement.dataset.facetReady = "true";
    }
  }

  function showLoadError(error) {
    dom.grid.setAttribute("aria-busy", "false");
    dom.grid.innerHTML = "";
    dom.emptyState.hidden = false;
    const heading = dom.emptyState.querySelector("h3");
    if (heading) heading.textContent = "Catalog unavailable.";
    dom.emptyCopy.textContent =
      `Could not load catalog.json (${error.message || "unknown error"}). Run "python -m facet catalog --site site" ` +
      "and serve this folder over HTTP.";
    dom.emptyReset.hidden = true;
    dom.resultCount.textContent = "0 collections";
    dom.heroCreditName.textContent = "Catalog unavailable";
    dom.heroCreditMeta.textContent = "";
    dom.heroCredit.disabled = true;
    dom.heroRandom.disabled = true;
    dom.variantSeg.innerHTML = "";
    dom.resSeg.innerHTML = "";
    dom.categoryChips.innerHTML = "";
    dom.devUrl.textContent = "catalog.json not found";
  }

  /* ------------------------------------------------------------------------
     Init
     ------------------------------------------------------------------------ */

  function cacheDom() {
    dom.header = $(".site-header");
    dom.heroLayers = $$(".hero-layer");
    dom.heroCredit = $("#hero-credit");
    dom.heroCreditName = $("#hero-credit-name");
    dom.heroCreditMeta = $("#hero-credit-meta");
    dom.heroRandom = $("#hero-random");
    dom.statItems = $("#stat-items");
    dom.statBackdrops = $("#stat-backdrops");
    dom.statVariants = $("#stat-variants");
    dom.statResolutions = $("#stat-resolutions");
    dom.categoryChips = $("#category-chips");
    dom.search = $("#search-input");
    dom.resultCount = $("#result-count");
    dom.variantSeg = $("#variant-seg");
    dom.resSeg = $("#res-seg");
    dom.grid = $("#catalog-grid");
    dom.emptyState = $("#empty-state");
    dom.emptyCopy = $("#empty-copy");
    dom.emptyReset = $("#empty-reset");
    dom.devUrl = $("#dev-url");
    dom.devUrlMeta = $("#dev-url-meta");
    dom.devCopy = $("#dev-copy");
    dom.footerMeta = $("#footer-meta");
    dom.lightbox = $("#lightbox");
    dom.lbShell = dom.lightbox.querySelector(".lightbox-shell");
    dom.lbClose = $("#lb-close");
    dom.lbImg = $("#lb-img");
    dom.lbImgWrap = $("#lb-img-wrap");
    dom.lbCaption = $("#lb-caption");
    dom.lbPrev = $("#lb-prev");
    dom.lbNext = $("#lb-next");
    dom.lbPanel = $("#lb-panel");
    dom.lbDot = $("#lb-dot");
    dom.lbCategory = $("#lb-category");
    dom.lbIndex = $("#lb-index");
    dom.lbTitle = $("#lb-title");
    dom.lbSub = $("#lb-sub");
    dom.lbVariantSeg = $("#lb-variant-seg");
    dom.lbResSeg = $("#lb-res-seg");
    dom.lbUrl = $("#lb-url");
    dom.lbCopy = $("#lb-copy");
    dom.lbOpen = $("#lb-open");
    dom.lbAllLinks = $("#lb-all-links");
    dom.lbLinks = $("#lb-links");
    dom.lbExtra = $("#lb-extra");
    dom.lbAssets = $("#lb-assets");
    dom.toast = $("#toast");
  }

  async function init() {
    cacheDom();
    setupChrome();
    bindControls();
    bindGrid();
    bindLightbox();
    renderSkeletons();

    try {
      const response = await fetch("catalog.json", { cache: "no-cache" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data || !Array.isArray(data.items)) throw new Error("invalid catalog format");
      setupCatalog(data);
    } catch (error) {
      showLoadError(error);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
