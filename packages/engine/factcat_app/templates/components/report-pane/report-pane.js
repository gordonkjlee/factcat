{#- A result pane: collapsing head (chevron or head click), copy and download, the chart's height divider, the SQL pane.
    Requires: setPaneOpen, syncRowDivider, exportFootnotes, cssToken, subtitleSegments, segmentsText, chartSubtitleClauses, saveLayout, resultsEl, .results as an inline-size container (report-strip.css), chart, setError, titleEl, #row-divider, pane, pane_label
    Context: layout_prefix, screen
    Provides: paneFor, setExportEnabled, csvCell, tsvCell, mdCell, downloadBlob, exportSlug, flashCopied, exportSqlFile, chartExportCanvas, .pane, .pane-head, .pane-toggle, .pane-actions, .icon-btn, .format-pop, .row-divider, #sql, #copy-sql, #sql-export
    Used by: index.html, funnel.html, retention.html
-#}
document.querySelectorAll(".pane-toggle").forEach((btn) => {
  btn.addEventListener("click", () => {
    const name = btn.getAttribute("data-pane");
    setPaneOpen(name, paneFor(name).classList.contains("closed"), true);
  });
});
document.querySelectorAll(".pane-head").forEach((head) => {
  head.addEventListener("click", (e) => {
    if (e.target.closest("button, input, select, details, a, label")) return;
    const btn = head.querySelector(".pane-toggle");
    if (btn) btn.click();
  });
});
