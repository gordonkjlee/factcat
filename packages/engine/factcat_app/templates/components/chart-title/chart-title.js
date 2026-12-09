{#- The chart's title in its pane head: the automatic one until it is typed over, kept once typed; Reset title gives the automatic one back. Exports and file names read it.
    Requires: defaultTitle, chartTitleReset
    Context: config, title_key
    Provides: titleEl, titleLockedEl, titleLocked, chartTitle, syncChartTitle, #chart-title, #reset-title, #chart_title_locked, .chart-title
    Used by: index.html, funnel.html, retention.html
-#}
const titleEl = document.getElementById("chart-title");
const titleLockedEl = document.getElementById("chart_title_locked");
function titleLocked() {
  return titleLockedEl.value === "true";
}
function chartTitle() {
  return titleLocked() ? titleEl.value : defaultTitle();
}
function syncChartTitle() {
  if (!titleLocked()) titleEl.value = defaultTitle();
}
titleEl.addEventListener("input", () => { titleLockedEl.value = "true"; });
document.getElementById("reset-title").addEventListener("click", () => {
  titleLockedEl.value = "false";
  titleEl.value = defaultTitle();
  chartTitleReset();
});
