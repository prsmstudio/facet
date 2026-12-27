/* ==========================================================================
   Facet Studio showcase — header state, reveals, copy buttons and toast
   ========================================================================== */

(() => {
  "use strict";

  const header = document.getElementById("site-header");
  const toastEl = document.getElementById("toast");
  let toastTimer = null;

  /* Header --------------------------------------------------------------- */

  const onScroll = () => {
    if (header) header.classList.toggle("is-scrolled", window.scrollY > 24);
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* Reveals -------------------------------------------------------------- */

  const reveals = Array.from(document.querySelectorAll("[data-reveal]"));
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

  /* Clipboard ------------------------------------------------------------ */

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

  function toast(message) {
    if (!toastEl) return;
    clearTimeout(toastTimer);
    toastEl.innerHTML =
      '<svg class="icon" aria-hidden="true"><use href="#i-check"/></svg><span></span>';
    toastEl.querySelector("span").textContent = message;
    toastEl.classList.add("is-visible");
    toastTimer = setTimeout(() => toastEl.classList.remove("is-visible"), 2400);
  }

  function markCopied(button) {
    if (!button) return;
    const span = button.querySelector("span");
    const use = button.querySelector("use");
    clearTimeout(button._copyTimer);
    if (span) {
      if (!button.dataset.originalLabel) button.dataset.originalLabel = span.textContent;
      span.textContent = "Copied!";
    }
    if (use) {
      if (!button.dataset.originalIcon) button.dataset.originalIcon = use.getAttribute("href") || "";
      use.setAttribute("href", "#i-check");
    }
    button.classList.add("is-copied");
    button._copyTimer = setTimeout(() => {
      if (span && button.dataset.originalLabel) span.textContent = button.dataset.originalLabel;
      if (use && button.dataset.originalIcon) use.setAttribute("href", button.dataset.originalIcon);
      button.classList.remove("is-copied");
      delete button.dataset.originalLabel;
      delete button.dataset.originalIcon;
    }, 1900);
  }

  const COPY_MESSAGES = {
    "copy-command": "Copied — facet studio",
    "copy-install": "Copied — setup commands",
  };

  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const text = button.getAttribute("data-copy") || "";
      const ok = await copyText(text);
      if (ok) {
        markCopied(button);
        toast(COPY_MESSAGES[button.id] || "Copied to clipboard");
      } else {
        toast("Clipboard blocked — select and copy the command manually");
      }
    });
  });
})();
