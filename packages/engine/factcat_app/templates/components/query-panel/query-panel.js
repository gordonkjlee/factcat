{#- The query panel beside the results: collapse, drag-resize, the flyout handle, persisted per screen.
    Requires: #f, #col-divider, #config-toggle, #config-collapse, #config-default, #config-wide, .results, post
    Context: layout_prefix, layout_save_url
    Provides: layoutForm, resultsEl, configColMax, saveLayout, setConfigCollapsed, bindDivider, setConfigWidth, CONFIG_COL_MIN, .col-divider, .col-toggle, .col-flyout, .filters
    Used by: index.html, funnel.html, retention.html
-#}
// --- Layout: collapsible panes, draggable dividers. Persisted via {{ layout_save_url }}.
const layoutForm = document.getElementById("f");
const resultsEl = document.querySelector(".results");
const CONFIG_COL_MIN = 256;
function configColMax() {
  return Math.max(CONFIG_COL_MIN, Math.min(640, Math.round(window.innerWidth * 0.5)));
}
function saveLayout(patch) {
  post("{{ layout_save_url }}", patch);
}
function setConfigCollapsed(collapsed, persist) {
  layoutForm.classList.toggle("config-collapsed", collapsed);
  const btn = document.getElementById("config-toggle");
  btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  btn.setAttribute("aria-label", collapsed ? "Expand the query panel" : "Collapse the query panel");
  if (persist) saveLayout({ {{ layout_prefix }}layout_config_collapsed: collapsed });
}
document.getElementById("config-toggle").addEventListener("click", () => {
  setConfigCollapsed(!layoutForm.classList.contains("config-collapsed"), true);
});
function bindDivider(el, opts) {
  el.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || (e.target && e.target.closest(".col-flyout"))) return;
    e.preventDefault();
    const startX = e.clientX;
    const startY = e.clientY;
    let moved = false;
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - startX) < 4 && Math.abs(ev.clientY - startY) < 4) return;
      if (!moved) {
        moved = true;
        el.classList.add("dragging");
        // Captured only once it is a drag: a captured press sends its click to
        // the divider, and the handle's own click (collapse) never fires.
        try { el.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers */ }
      }
      opts.drag(ev);
    };
    const up = () => {
      el.classList.remove("dragging");
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
      opts.end(moved);
      if (moved) {
        // The click that ends a drag must not toggle anything; none may follow.
        const eat = (ev) => {
          ev.stopPropagation();
          ev.preventDefault();
        };
        window.addEventListener("click", eat, { capture: true, once: true });
        setTimeout(() => window.removeEventListener("click", eat, { capture: true }), 0);
      }
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
  });
  el.addEventListener("dblclick", (e) => {
    // Folded, the tab is all there is to double-click: it opens the panel, as the strip did.
    const folded = layoutForm.classList.contains("config-collapsed") && e.target.closest("#config-toggle");
    if (e.target && e.target.closest("button") && !folded) return;
    opts.reset();
  });
}
let configColPx = 0;
const CONFIG_COL_WIDE = 560;
function setConfigWidth(px, persist) {
  setConfigCollapsed(false, false);
  configColPx = px;
  if (px) layoutForm.style.setProperty("--fc-config-col", px + "px");
  else layoutForm.style.removeProperty("--fc-config-col");
  if (persist) saveLayout({ {{ layout_prefix }}layout_config_px: px, {{ layout_prefix }}layout_config_collapsed: false });
}
bindDivider(document.getElementById("col-divider"), {
  drag: (e) => {
    if (layoutForm.classList.contains("config-collapsed")) setConfigCollapsed(false, false);
    const left = layoutForm.getBoundingClientRect().left;
    configColPx = Math.round(Math.min(configColMax(), Math.max(CONFIG_COL_MIN, e.clientX - left)));
    layoutForm.style.setProperty("--fc-config-col", configColPx + "px");
  },
  end: (moved) => {
    if (moved) saveLayout({ {{ layout_prefix }}layout_config_px: configColPx, {{ layout_prefix }}layout_config_collapsed: false });
  },
  reset: () => setConfigWidth(0, true),
});
document.getElementById("config-collapse").addEventListener("click", () => setConfigCollapsed(true, true));
document.getElementById("config-default").addEventListener("click", () => setConfigWidth(0, true));
document.getElementById("config-wide").addEventListener("click", () => {
  setConfigWidth(Math.min(configColMax(), CONFIG_COL_WIDE), true);
});
