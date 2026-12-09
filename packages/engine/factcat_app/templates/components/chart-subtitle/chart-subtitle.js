{#- The line under a chart's title: what the chart counted that its picture does not show.
    Requires: FILTER_UI, #chart-subtitle
    Provides: setChartSubtitle, fitChartSubtitle, subtitleSegments, appendSegments, segmentsText, .chart-subtitle
    Used by: index.html, funnel.html, retention.html
-#}
// The clauses come from the server's chart_subtitle, for the form that ran.
// At most two lines: the shared filters that do not fit fold into "+N more".
// var, not let: a page may clear the subtitle before this include has run.
var chartSubtitleClauses = [];
function appendSegments(el, segments) {
  (segments || []).forEach((seg) => {
    if (seg.sql != null) {
      const code = el.appendChild(document.createElement("code"));
      code.className = "fc-sql";
      code.textContent = seg.sql;
    } else if (seg.text) {
      el.appendChild(document.createTextNode(seg.text));
    }
  });
}
function segmentsText(segments) {
  return (segments || []).map((seg) => (seg.sql != null ? seg.sql : seg.text || "")).join("");
}
// The clauses as one run of segments with the last `drop` filters folded.
function subtitleSegments(clauses, drop) {
  const copy = FILTER_UI.explain || {};
  const keep = (clauses || []).filter((c) => c.kind === "filter").length - (drop || 0);
  const out = [];
  let filters = 0;
  let folded = false;
  const next = () => { if (out.length) out.push({text: " · "}); };
  (clauses || []).forEach((clause) => {
    if (clause.kind === "filter" && ++filters > keep) {
      if (folded) return;
      folded = true;
      next();
      out.push({text: String(copy[drop === 1 ? "sub_more_one" : "sub_more"] || "").replace("{n}", drop)});
      return;
    }
    next();
    out.push(...clause.parts);
  });
  return out;
}
function fitChartSubtitle() {
  const el = document.getElementById("chart-subtitle");
  const clauses = chartSubtitleClauses;
  el.textContent = "";
  el.hidden = !clauses.length;
  if (el.hidden) return;
  appendSegments(el, subtitleSegments(clauses, 0));
  const most = 2 * parseFloat(getComputedStyle(el).lineHeight) + 1;
  const filters = clauses.filter((c) => c.kind === "filter").length;
  for (let drop = 1; drop <= filters && el.getBoundingClientRect().height > most; drop += 1) {
    el.textContent = "";
    appendSegments(el, subtitleSegments(clauses, drop));
  }
}
function setChartSubtitle(clauses) {
  chartSubtitleClauses = Array.isArray(clauses) ? clauses : [];
  fitChartSubtitle();
}
// A pane or column drag changes the width without a window resize.
(function () {
  let width = 0;
  const box = document.getElementById("chart-subtitle").parentElement;
  new ResizeObserver(() => {
    if (box.clientWidth === width) return;
    width = box.clientWidth;
    if (chartSubtitleClauses.length) fitChartSubtitle();
  }).observe(box);
})();
