{#- The query panel beside the results: collapse, drag-resize, the flyout handle, persisted per screen.
    Requires: #f, .col-edge, #col-divider, #config-toggle, #config-collapse, #config-default, #config-wide, #config-side, #query-panel (on .filters), .results, post
    Context: layout_prefix, layout_save_url
    Provides: layoutForm, resultsEl, configColMax, saveLayout, setConfigCollapsed, bindDivider, setConfigWidth, setConfigSide, CONFIG_COL_MIN, .col-edge, .col-divider, .col-handle, .col-toggle, .col-flyout, .filters
    The edge is the separator (the only resize role, focusable, its value the panel's share of the window) and a
    sibling group of buttons; the pointer drags from anywhere on the edge but the flyout, as before.
    Used by: index.html, funnel.html, retention.html
-#}
// --- Layout: collapsible panes, draggable dividers. Persisted via {{ layout_save_url }}.
const layoutForm = document.getElementById("f");
const resultsEl = document.querySelector(".results");
const CONFIG_COL_MIN = 256;
function configColMax() {
  return Math.max(CONFIG_COL_MIN, Math.min(640, Math.round(window.innerWidth * 0.5)));
}
// An arrow key's save waits for the keys to stop. Any other layout save sends it along underneath its own
// patch, so a fold right after an arrow is the last word and the new width is still kept.
let keySaveTimer = 0;
let keyPending = null;
function saveLayout(patch) {
  if (keyPending) {
    clearTimeout(keySaveTimer);
    patch = { ...keyPending, ...patch };
    keyPending = null;
  }
  post("{{ layout_save_url }}", patch);
}
function setConfigCollapsed(collapsed, persist) {
  layoutForm.classList.toggle("config-collapsed", collapsed);
  const btn = document.getElementById("config-toggle");
  btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
  btn.setAttribute("aria-label", collapsed ? "Expand the query panel" : "Collapse the query panel");
  if (persist) saveLayout({ {{ layout_prefix }}layout_config_collapsed: collapsed });
  syncDividerValue();
}
function dockedRight() {
  return layoutForm.classList.contains("dock-right");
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
    if (e.target && e.target.closest("button")) return;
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
  syncDividerValue();
}
bindDivider(document.querySelector(".col-edge"), {
  drag: (e) => {
    if (layoutForm.classList.contains("config-collapsed")) setConfigCollapsed(false, false);
    const box = layoutForm.getBoundingClientRect();
    const wanted = dockedRight() ? box.right - e.clientX : e.clientX - box.left;
    configColPx = Math.round(Math.min(configColMax(), Math.max(CONFIG_COL_MIN, wanted)));
    layoutForm.style.setProperty("--fc-config-col", configColPx + "px");
    syncDividerValue();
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
// The side is one setting for every report screen; the width stays this screen's own.
function setConfigSide(side, persist) {
  const right = side === "right";
  layoutForm.classList.toggle("dock-right", right);
  const btn = document.getElementById("config-side");
  btn.title = right ? "Move panel to the left" : "Move panel to the right";
  btn.setAttribute("aria-label", right ? "Move the query panel to the left" : "Move the query panel to the right");
  if (persist) saveLayout({ layout_config_side: right ? "right" : "left" });
}
document.getElementById("config-side").addEventListener("click", () => {
  setConfigSide(dockedRight() ? "left" : "right", true);
});
// The separator says how wide the panel is, and the arrow keys move its edge as a drag would.
const colDivider = document.getElementById("col-divider");
function shownConfigPx() {
  if (layoutForm.classList.contains("config-collapsed")) return 0;
  const panel = layoutForm.querySelector(".filters");
  return panel ? Math.round(panel.getBoundingClientRect().width) : 0;
}
function syncDividerValue() {
  // Looked up here, not through colDivider: the setters above may run before that line does.
  const colDivider = document.getElementById("col-divider");
  // A window splitter's value is the share of the window the panel takes, and its minimum is folded (0).
  const pct = (px) => String(Math.round((px / window.innerWidth) * 100));
  colDivider.setAttribute("aria-valuemin", "0");
  colDivider.setAttribute("aria-valuemax", pct(configColMax()));
  const shown = shownConfigPx();
  colDivider.setAttribute("aria-valuenow", pct(shown));
  if (shown) colDivider.removeAttribute("aria-valuetext");
  else colDivider.setAttribute("aria-valuetext", "Folded");
}
colDivider.addEventListener("keydown", (e) => {
  if (e.target !== colDivider) return;
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    setConfigCollapsed(!layoutForm.classList.contains("config-collapsed"), true);
    return;
  }
  if (e.key === "Home") {
    e.preventDefault();
    setConfigWidth(0, true);
    return;
  }
  if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
  e.preventDefault();
  const step = e.shiftKey ? 64 : 16;
  // The edge moves the way the arrow points: toward the results widens the panel.
  const outward = (e.key === "ArrowRight") !== dockedRight();
  // A folded panel opens at the width it had before the step is taken from it.
  if (layoutForm.classList.contains("config-collapsed")) setConfigCollapsed(false, false);
  const from = shownConfigPx() || CONFIG_COL_MIN;
  const px = Math.round(Math.min(configColMax(), Math.max(CONFIG_COL_MIN, from + (outward ? step : -step))));
  setConfigWidth(px, false);
  clearTimeout(keySaveTimer);
  keyPending = { {{ layout_prefix }}layout_config_px: configColPx, {{ layout_prefix }}layout_config_collapsed: false };
  keySaveTimer = setTimeout(() => {
    const patch = keyPending;
    keyPending = null;
    if (patch) post("{{ layout_save_url }}", patch);
  }, 300);
});
syncDividerValue();
window.addEventListener("resize", syncDividerValue);
// Leaving the page inside an arrow's wait: only a keepalive post outlives the document.
window.addEventListener("pagehide", () => {
  if (!keyPending) return;
  clearTimeout(keySaveTimer);
  const patch = keyPending;
  keyPending = null;
  post("{{ layout_save_url }}", patch, { keepalive: true });
});
