let chartHeightPx = 0;
bindDivider(document.getElementById("row-divider"), {
  drag: (e) => {
    const top = document.querySelector(".pane-chart").getBoundingClientRect().top;
    const max = Math.max(128, window.innerHeight - 220);
    chartHeightPx = Math.round(Math.min(max, Math.max(128, e.clientY - top)));
    resultsEl.style.setProperty("--fc-chart-px", chartHeightPx + "px");
  },
  end: (moved) => {
    if (moved && chartHeightPx) saveLayout({ {{ layout_prefix }}layout_chart_px: chartHeightPx });
  },
  reset: () => {
    chartHeightPx = 0;
    resultsEl.style.removeProperty("--fc-chart-px");
    saveLayout({ {{ layout_prefix }}layout_chart_px: 0 });
  },
});
function paneFor(name) {
  return document.querySelector(".pane-" + name);
}
