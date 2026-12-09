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
    try { el.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointers */ }
    const move = (ev) => {
      if (!moved && Math.abs(ev.clientX - startX) < 4 && Math.abs(ev.clientY - startY) < 4) return;
      if (!moved) {
        moved = true;
        el.classList.add("dragging");
      }
      opts.drag(ev);
    };
    const up = () => {
      el.classList.remove("dragging");
      el.removeEventListener("pointermove", move);
      el.removeEventListener("pointerup", up);
      el.removeEventListener("pointercancel", up);
      opts.end(moved);
      if (moved) {
        // A drag that started on the toggle must not fire its click.
        el.addEventListener("click", (ev) => {
          ev.stopPropagation();
          ev.preventDefault();
        }, { capture: true, once: true });
      }
    };
    el.addEventListener("pointermove", move);
    el.addEventListener("pointerup", up);
    el.addEventListener("pointercancel", up);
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
