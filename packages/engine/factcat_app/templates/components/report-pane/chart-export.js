// Greedy word wrap; `most` lines, the last one cut with an ellipsis.
function wrapCanvasText(g, text, width, most) {
  const lines = [];
  let line = "";
  for (const word of String(text || "").split(/\s+/).filter(Boolean)) {
    const next = line ? line + " " + word : word;
    if (line && g.measureText(next).width > width) {
      lines.push(line);
      line = word;
    } else {
      line = next;
    }
  }
  if (line) lines.push(line);
  if (most && lines.length > most) {
    const kept = lines.slice(0, most);
    let last = kept[most - 1];
    while (last && g.measureText(last + "…").width > width) last = last.slice(0, -1);
    kept[most - 1] = last + "…";
    return kept;
  }
  return lines;
}
// The chart as a picture that can be read away from the page: title,
// subtitle, the chart and its footnotes.
function chartExportCanvas(scale, transparent) {
  const src = chart.canvas;
  const cssW = src.clientWidth || src.width;
  const cssH = src.clientHeight || src.height;
  const pad = 16;
  const width = cssW - pad * 2;
  const family = getComputedStyle(titleEl).fontFamily || "system-ui, sans-serif";
  const fonts = {title: "600 15px " + family, sub: "12px " + family, foot: "11px " + family};
  const probe = document.createElement("canvas").getContext("2d");
  probe.font = fonts.title;
  const title = wrapCanvasText(probe, titleEl.value || titleEl.placeholder, width, 2);
  probe.font = fonts.sub;
  const clauses = chartSubtitleClauses || [];
  const filters = clauses.filter((c) => c.kind === "filter").length;
  let sub = wrapCanvasText(probe, segmentsText(subtitleSegments(clauses, 0)), width);
  for (let drop = 1; drop <= filters && sub.length > 2; drop += 1) {
    sub = wrapCanvasText(probe, segmentsText(subtitleSegments(clauses, drop)), width);
  }
  sub = sub.slice(0, 2);
  probe.font = fonts.foot;
  const foot = exportFootnotes().flatMap((note) => wrapCanvasText(probe, note, width));
  const head = pad + title.length * 20 + sub.length * 16 + (sub.length ? 4 : 0) + 6;
  const tail = foot.length ? 6 + foot.length * 15 + pad : pad / 2;
  const off = document.createElement("canvas");
  off.width = Math.round(cssW * scale);
  off.height = Math.round((head + cssH + tail) * scale);
  const g = off.getContext("2d");
  g.scale(scale, scale);
  if (!transparent) {
    g.fillStyle = getComputedStyle(document.querySelector(".pane-chart")).backgroundColor;
    g.fillRect(0, 0, cssW, head + cssH + tail);
  }
  g.textBaseline = "top";
  let y = pad;
  g.fillStyle = cssToken("--fc-ink", "#1C1917");
  g.font = fonts.title;
  title.forEach((line) => { g.fillText(line, pad, y); y += 20; });
  g.fillStyle = cssToken("--fc-slate", "#5C6B73");
  g.font = fonts.sub;
  sub.forEach((line) => { g.fillText(line, pad, y); y += 16; });
  g.drawImage(src, 0, head, cssW, cssH);
  y = head + cssH + 6;
  g.font = fonts.foot;
  foot.forEach((line) => { g.fillText(line, pad, y); y += 15; });
  return off;
}
document.querySelectorAll("[data-chart-export]").forEach((btn) => {
  btn.addEventListener("click", () => {
    btn.closest("details").removeAttribute("open");
    if (!chart) return;
    const kind = btn.getAttribute("data-chart-export");
    const scale = kind === "png" ? 1 : 2;
    const off = chartExportCanvas(scale, kind === "png2xt");
    const a = document.createElement("a");
    a.href = off.toDataURL("image/png");
    a.download = exportSlug() + ".png";
    a.click();
  });
});
document.getElementById("copy-chart").addEventListener("click", async () => {
  if (!chart) return;
  // Copy with the pane background painted: a transparent PNG pastes as
  // unreadable ink-on-nothing in dark theme.
  const off = chartExportCanvas(2, false);
  const blob = await new Promise((resolve) => off.toBlob(resolve, "image/png"));
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    flashCopied(document.getElementById("copy-chart"));
  } catch (err) {
    setError("Could not copy image. Use the download menu instead.");
  }
});
