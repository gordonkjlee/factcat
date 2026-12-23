{#- Event volume: rows per charted event per period, in a pane under the chart and run as its own job.
    Requires: daysText, payload, estimateKey, syncCostGate, resultKey, resultGrain, bucketLabel, chartFurniture, cssToken, applySeps, shortError, setExportEnabled, exportSlug, downloadBlob, flashCopied, formatBytes, bytesLabel, overrideLabel, NO_ANSWER, GRAIN_HEADERS, SERIES_COLORS
    Context: config
    Provides: CHART_Y_AXIS_PX, volumePaneOpen, runVolume, drawVolume, volumeReset, volumeChartFailed, volumeChartLines, volumeChartBand, volumeEstimateNote, volumeTint, syncVolumeHead, syncVolumeStale, #copy-volume, #volume-summary
    Used by: index.html
-#}
// Event volume pane: rows per charted event per period, its own job beside the
// chart. `var`, not `let`: the page's stale-note and cost-gate syncs can run
// before this block during boot.
var VOLUME_ROWS_SHOWN = 8;
var VOLUME_ROW_REM = 2.4;
// The x axis's drawn height, measured on the first draw and kept for the next.
var volumeAxisDrawnPx = 0;
// The chart and the panel share this y-axis width, so their plot areas share
// a left edge and each bar sits under its point.
var CHART_Y_AXIS_PX = 56;
var VOLUME_UNITS = { day: "day", week: "week", month: "month", hour: "hour" };
var VOLUME_WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
var VOLUME_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
var volumeState = "idle";
var volumeData = null;
var volumeKey = null;
var volumeFailText = "";
var volumeGen = 0;
var volumeAbort = null;
var volumeChart = null;
var volumeShowAll = false;
var volumeHoverY = null;

function volumePaneOpen() {
  const pane = document.querySelector(".pane-volume");
  return !!pane && !pane.classList.contains("closed");
}
function syncVolumeHead() {
  const el = document.getElementById("volume-summary");
  el.classList.remove("unusual");
  if (!volumePaneOpen()) {
    el.textContent = "Not counted while this panel is closed.";
    return;
  }
  const n = volumeState === "ready" && volumeData ? volumeData.unusual || 0 : 0;
  if (!n) {
    el.textContent = "";
    return;
  }
  el.textContent = n + " unusual " + (VOLUME_UNITS[volumeData.grain] || "period") + (n === 1 ? "" : "s");
  el.classList.add("unusual");
}
function syncVolumeStale() {
  const el = document.getElementById("volume-stale");
  if (!el) return;
  const stale = volumeState === "ready" && !!volumeKey && resultKey(payload()) !== volumeKey;
  el.hidden = !stale;
  el.textContent = stale ? "Showing the last run. Run again to apply form changes." : "";
}
// The chart's band and tooltip line read this; only a panel whose periods are
// the chart's own periods can mark them.
function volumeAligned() {
  return volumePaneOpen() && volumeState === "ready" && !!volumeData && !!lastRun
    && volumeData.grain === resultGrain() && volumeKey === lastRun.key;
}
function volumeFlagsAt(label) {
  if (!volumeAligned()) return [];
  return volumeData.rows.filter((r) => r.flag && bucketLabel(r.bucket, volumeData.grain) === label);
}
function volumeEventName(ev) {
  return ev == null ? "All rows" : String(ev);
}
function volumeNumber(n) {
  const x = Number(n);
  if (!Number.isFinite(x)) return String(n ?? "");
  return applySeps(String(x >= 10 || Number.isInteger(x) ? Math.round(x) : x.toFixed(1)));
}
function volumeDate(raw) {
  const m = String(raw || "").match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
  if (!m) return null;
  return { d: new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])), hm: m[4] != null ? m[4] + ":" + m[5] : "" };
}
function volumePeriodText(raw, grain) {
  const p = volumeDate(raw);
  if (!p) return String(raw || "");
  const day = p.d.getUTCDate() + " " + VOLUME_MONTHS[p.d.getUTCMonth()];
  const dow = VOLUME_WEEKDAYS[p.d.getUTCDay()].slice(0, 3);
  if (grain === "week") return "Week of " + day;
  if (grain === "month") return VOLUME_MONTHS[p.d.getUTCMonth()] + " " + p.d.getUTCFullYear();
  if (grain === "hour") return dow + " " + day + " " + p.hm;
  return dow + " " + day;
}
function volumeUsual(row) {
  if (row.typical == null) return "";
  let who = "usually";
  if (row.same_weekday) {
    const p = volumeDate(row.bucket);
    if (p) who = "a " + VOLUME_WEEKDAYS[p.d.getUTCDay()] + " is usually";
  } else if (row.same_hour) {
    const p = volumeDate(row.bucket);
    if (p && p.hm) who = p.hm + " is usually";
  }
  return who + " ~" + volumeNumber(row.typical);
}
function volumeRowsText(n) {
  return volumeNumber(n) + " row" + (Number(n) === 1 ? "" : "s");
}
function volumeTooltip(row, grain) {
  const parts = [volumePeriodText(row.bucket, grain), volumeEventName(row.event), volumeRowsText(row.rows)];
  if (row.incomplete) {
    const span = volumeData && volumeData.partial_days && volumeData.partial_days[String(row.bucket).slice(0, 10)];
    parts.push("partial, " + (span ? daysText(span) : grain === "hour" ? "this hour" : "through today"));
  } else if (row.flag === "empty") {
    parts.push(volumeUsual(row));
  } else if (row.flag) {
    const pct = Math.round((row.rows - row.typical) / row.typical * 100);
    parts.push(volumeUsual(row) + " (" + (pct > 0 ? "+" : "−") + Math.abs(pct) + " %)");
  }
  return parts.join(" · ");
}
// The chart's tooltip line for a flagged period.
function volumeChartLines(label) {
  return volumeFlagsAt(label).map((r) => "Event volume: " + volumeEventName(r.event) + " "
    + volumeRowsText(r.rows) + (r.typical != null ? " (usually ~" + volumeNumber(r.typical) + ")" : ""));
}
function volumeChartBand(furn) {
  return {
    id: "fcVolumeBand",
    beforeDatasetsDraw(c) {
      const labels = c.data.labels || [];
      const marked = labels.map((l, i) => (volumeFlagsAt(l).length ? i : -1)).filter((i) => i >= 0);
      if (!marked.length) return;
      const x = c.scales.x;
      const area = c.chartArea;
      const step = labels.length > 1
        ? Math.abs(x.getPixelForValue(1) - x.getPixelForValue(0))
        : area.right - area.left;
      const g = c.ctx;
      g.save();
      g.fillStyle = furn.ochre;
      g.globalAlpha = 0.06;
      marked.forEach((i) => {
        const cx = x.getPixelForValue(i);
        const left = Math.max(area.left, cx - step / 2);
        const right = Math.min(area.right, cx + step / 2);
        g.fillRect(left, area.top, right - left, area.bottom - area.top);
      });
      g.restore();
    },
  };
}
function volumeEstimateNote(bytes) {
  return bytes != null ? "Includes " + formatBytes(bytes) + " for Event volume." : "";
}
function volumeAxisPx() {
  return chart && chart.scales && chart.scales.y ? chart.scales.y.width : CHART_Y_AXIS_PX;
}
function volumeTint(hex, alpha) {
  const m = String(hex).trim().match(/^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i);
  if (!m) return hex;
  return "rgba(" + [1, 2, 3].map((i) => parseInt(m[i], 16)).join(", ") + ", " + alpha + ")";
}
function volumeHatch(color) {
  const tile = document.createElement("canvas");
  tile.width = 6;
  tile.height = 6;
  const g = tile.getContext("2d");
  g.strokeStyle = color;
  g.lineWidth = 1.5;
  g.beginPath();
  g.moveTo(0, 6);
  g.lineTo(6, 0);
  g.stroke();
  return g.createPattern(tile, "repeat");
}
function volumeCaption(data) {
  const grain = data.grain;
  const unit = VOLUME_UNITS[grain] || grain;
  const allRows = data.names.length === 1 && data.names[0].event == null;
  let text = allRows
    ? "Events per " + unit + " in the table, before filters."
    : "Events per " + unit + " for each event name"
      + (grain === "week" ? ", weeks starting " + (data.week_start === "sunday" ? "Sunday" : "Monday") : "")
      + ", before filters and breakdowns.";
  const chartGrain = resultGrain();
  if (chartGrain === "hour_of_day" || chartGrain === "day_of_week") {
    text += " " + (chartGrain === "hour_of_day" ? "Hour of day" : "Day of week")
      + " folds time into a cycle, which would hide a gap, so these bars do not line up with the chart.";
  } else if (data.names.length > 1) {
    text += " Each event has its own scale.";
  }
  return text;
}
function renderVolumeNote(segments) {
  const el = document.getElementById("volume-note");
  el.innerHTML = "";
  if (!Array.isArray(segments) || !segments.length) {
    el.hidden = true;
    return;
  }
  segments.forEach((s) => {
    if ("event" in s) {
      const strong = document.createElement("strong");
      strong.textContent = s.event;
      el.appendChild(strong);
    } else {
      el.appendChild(document.createTextNode(s.text || ""));
    }
  });
  el.hidden = false;
}
function renderVolume() {
  const ready = volumeState === "ready" && !!volumeData;
  const empty = document.getElementById("volume-empty");
  empty.hidden = ready || volumeState === "running" || volumeState === "fail";
  empty.textContent = volumeState === "chart-failed" ? "Not counted: the chart did not run." : "Runs with the chart.";
  document.getElementById("volume-loading").hidden = volumeState !== "running";
  const fail = document.getElementById("volume-fail");
  fail.hidden = volumeState !== "fail";
  fail.textContent = volumeState === "fail" ? volumeFailText : "";
  document.getElementById("volume-caption").hidden = !ready;
  document.getElementById("volume-canvas").hidden = !ready;
  const more = document.getElementById("volume-more");
  const limit = document.getElementById("volume-limit");
  if (ready) {
    document.getElementById("volume-caption").textContent = volumeCaption(volumeData);
    const n = volumeData.names.length;
    more.hidden = volumeShowAll || n <= VOLUME_ROWS_SHOWN;
    more.textContent = "Show all " + n + " events";
    renderVolumeNote(volumeData.note);
    limit.hidden = !volumeData.truncated;
    limit.textContent = volumeData.truncated
      ? "Showing only the newest " + Number(volumeData.limit).toLocaleString() + " rows; older ones were cut."
      : "";
  } else {
    more.hidden = true;
    renderVolumeNote(null);
    limit.hidden = true;
  }
  setExportEnabled("copy-volume", "volume-export", ready && volumeData.rows.length > 0);
  syncVolumeHead();
  syncVolumeStale();
  drawVolume();
}
function drawVolume() {
  if (volumeChart) {
    volumeChart.destroy();
    volumeChart = null;
  }
  if (volumeState !== "ready" || !volumeData || !window.Chart || !volumePaneOpen()) return;
  const furn = chartFurniture();
  const ochre = cssToken("--fc-ochre", "#C4841D");
  const ochreDeep = cssToken("--fc-ochre-deep", "#9A6814");
  const slate = cssToken("--fc-slate", "#5C6B73");
  const bar = volumeTint(slate, 0.55);
  const grain = volumeData.grain;
  const names = volumeShowAll ? volumeData.names : volumeData.names.slice(0, VOLUME_ROWS_SHOWN);
  const aligned = volumeAligned() && chart && chart.data && chart.data.labels;
  const byName = new Map();
  const own = [];
  for (const row of volumeData.rows) {
    const label = bucketLabel(row.bucket, grain);
    if (!own.includes(label)) own.push(label);
    const key = volumeEventName(row.event);
    if (!byName.has(key)) byName.set(key, new Map());
    byName.get(key).set(label, row);
  }
  const labels = aligned ? chart.data.labels.slice() : own;
  const hatch = volumeHatch(ochre);
  const wrap = document.getElementById("volume-canvas");
  const rowPx = VOLUME_ROW_REM * (parseFloat(getComputedStyle(document.documentElement).fontSize) || 16);
  const fit = () => { wrap.style.height = (names.length * rowPx + volumeAxisDrawnPx) + "px"; };
  fit();
  const scales = {
    x: {
      type: "category",
      offset: aligned ? !!chart.scales.x.options.offset : true,
      ticks: { maxRotation: 0, autoSkip: true, color: furn.ink },
      border: { color: furn.line },
      grid: { display: false },
    },
  };
  const meta = [];
  // Chart.js lays a stack out bottom-up, so the first card's row is declared last.
  const datasets = names.map((n, i) => {
    const key = volumeEventName(n.event);
    const rows = byName.get(key) || new Map();
    const cells = labels.map((l) => rows.get(l) || null);
    const max = cells.reduce((m, r) => Math.max(m, r ? r.rows : 0), 0);
    const axis = "v" + (names.length - 1 - i);
    const fills = cells.map((r) => (!r ? "transparent" : r.incomplete ? hatch : r.flag ? ochre : bar));
    meta.push({ name: key, card: n.card || 0, max, axis, cells });
    scales[axis] = {
      type: "linear",
      position: "left",
      stack: "fc-volume",
      stackWeight: 1,
      min: 0,
      // Headroom above the tallest bar carries the row's label line.
      max: (max || 1) * 1.6,
      ticks: { display: false },
      grid: { display: false },
      border: { display: false },
      afterFit: (s) => { s.width = volumeAxisPx(); },
    };
    return {
      label: key,
      yAxisID: axis,
      data: cells.map((r) => (r ? r.rows : null)),
      backgroundColor: fills,
      // Hovering one row must not tint the others at that period.
      hoverBackgroundColor: fills,
      // One bar per period per row: the rows are stacked scales, not a group.
      grouped: false,
      barPercentage: 0.8,
      categoryPercentage: 0.9,
      clip: false,
    };
  });
  const ordered = Object.fromEntries(
    Object.entries(scales).sort(([a], [b]) => (a === "x" ? -1 : b === "x" ? 1 : a.localeCompare(b, undefined, { numeric: true })))
  );
  volumeChart = new Chart(document.getElementById("volume-chart"), {
    type: "bar",
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "x", intersect: false },
      scales: ordered,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: furn.snow,
          titleColor: furn.ink,
          bodyColor: furn.ink,
          borderColor: furn.line,
          borderWidth: 1,
          displayColors: false,
          filter: (item) => {
            const s = item.chart.scales[item.dataset.yAxisID];
            const row = meta[item.datasetIndex].cells[item.dataIndex];
            return !!row && volumeHoverY != null && volumeHoverY >= s.top && volumeHoverY <= s.bottom;
          },
          callbacks: {
            title: () => "",
            label: (item) => volumeTooltip(meta[item.datasetIndex].cells[item.dataIndex], grain),
          },
        },
      },
    },
    plugins: [{
      id: "fcVolumeRows",
      beforeEvent(c, args) {
        volumeHoverY = args.event.type === "mouseout" ? null : args.event.y;
      },
      afterDatasetsDraw(c) {
        const g = c.ctx;
        g.save();
        meta.forEach((m, i) => {
          const s = c.scales[m.axis];
          const bars = c.getDatasetMeta(i).data;
          // Nothing is still something: a 0 period gets a stub on the baseline,
          // ochre only when it is flagged, as a bar is.
          if (m.max > 0) {
            m.cells.forEach((r, j) => {
              if (!r || r.rows !== 0 || !bars[j]) return;
              const w = bars[j].width || 4;
              g.fillStyle = r.incomplete ? hatch : r.flag ? ochre : bar;
              g.fillRect(bars[j].x - w / 2, s.bottom - 2, w, 2);
            });
          }
          const y = s.top + 8;
          let x = c.chartArea.left;
          g.fillStyle = SERIES_COLORS[m.card % SERIES_COLORS.length];
          g.beginPath();
          g.arc(x + 4, y, 3.5, 0, Math.PI * 2);
          g.fill();
          x += 12;
          g.font = "11px ui-sans-serif, system-ui, sans-serif";
          g.textBaseline = "middle";
          g.textAlign = "left";
          g.fillStyle = furn.ink;
          g.fillText(m.name, x, y);
          x += g.measureText(m.name).width;
          const tail = m.max > 0 ? " · max " + volumeRowsText(m.max) : " · no rows in this range";
          g.fillStyle = m.max > 0 ? slate : ochreDeep;
          g.fillText(tail, x, y);
        });
        g.restore();
      },
    }],
  });
  const drawn = volumeChart.scales.x.height;
  if (Math.abs(drawn - volumeAxisDrawnPx) > 0.1) {
    volumeAxisDrawnPx = drawn;
    fit();
    volumeChart.resize();
  }
}
function volumeFailCopy(data) {
  let reason;
  if (data.over_cap) {
    reason = data.bytes != null
      ? "it would read " + bytesLabel(data.bytes) + (data.cap != null ? ", over your " + bytesLabel(data.cap) + " limit" : ", over your limit")
        + ". Tick \u201c" + overrideLabel() + "\u201d to count it"
      : "it would read more than your limit";
  } else {
    reason = shortError(data.error || NO_ANSWER).replace(/[.\s]+$/, "");
  }
  return "Event volume did not run: " + reason + ". The chart is unaffected.";
}
async function runVolume(body) {
  const gen = ++volumeGen;
  if (volumeAbort) volumeAbort.abort();
  volumeAbort = typeof AbortController === "function" ? new AbortController() : null;
  volumeState = "running";
  renderVolume();
  let data;
  try {
    const res = await fetch("/api/volume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: volumeAbort ? volumeAbort.signal : undefined,
    });
    data = await res.json();
  } catch (err) {
    if (gen !== volumeGen) return;
    data = { ok: false, error: String((err && err.message) || err) };
  }
  if (gen !== volumeGen) return;
  if (!data.ok) {
    volumeState = "fail";
    volumeFailText = volumeFailCopy(data);
    volumeData = null;
    if (data.over_cap) {
      volumeCapBlock = estimateKey(body);
      syncCostGate();
    }
  } else {
    volumeState = "ready";
    volumeData = data;
    volumeKey = resultKey(body);
    volumeShowAll = false;
  }
  renderVolume();
  if (chart) chart.update("none");
}
// A Run with the pane closed counts nothing, so what the pane held no longer
// describes the chart: it must neither band the chart nor reopen as current.
function volumeReset() {
  volumeGen += 1;
  if (volumeAbort) volumeAbort.abort();
  volumeAbort = null;
  volumeState = "idle";
  volumeData = null;
  volumeKey = null;
  renderVolume();
}
// The chart's failure skips the panel: its answer would describe a run that
// did not happen.
function volumeChartFailed() {
  volumeGen += 1;
  if (volumeAbort) volumeAbort.abort();
  volumeAbort = null;
  volumeState = "chart-failed";
  volumeData = null;
  renderVolume();
}
function volumeExportRows() {
  return volumeData ? volumeData.rows : [];
}
function volumeHead() {
  return [GRAIN_HEADERS[volumeData.grain] || "Period", "Event", "Rows", "Flag"];
}
function exportVolume(kind) {
  if (!volumeData) return;
  const slug = exportSlug() + "-event-volume";
  const rows = volumeExportRows();
  if (kind === "csv" || kind === "tsv") {
    const sep = kind === "csv" ? "," : "\t";
    const cell = kind === "csv" ? csvCell : tsvCell;
    const lines = [["bucket", "event", "rows", "flag", "incomplete"].map(cell).join(sep)];
    rows.forEach((r) => lines.push(
      [r.bucket, volumeEventName(r.event), r.rows, r.flag || "", r.incomplete ? "true" : "false"].map(cell).join(sep)
    ));
    downloadBlob(lines.join("\n"), slug + "." + kind, kind === "csv" ? "text/csv" : "text/tab-separated-values");
    return;
  }
  if (kind === "json") {
    const out = rows.map((r) => ({
      bucket: r.bucket, event: r.event, rows: r.rows, flag: r.flag || null, incomplete: !!r.incomplete,
    }));
    downloadBlob(JSON.stringify(out, null, 2), slug + ".json", "application/json");
    return;
  }
  const head = volumeHead();
  const md = ["| " + head.map(mdCell).join(" | ") + " |", "| " + head.map(() => "---").join(" | ") + " |"];
  rows.forEach((r) => md.push("| " + [
    bucketLabel(r.bucket, volumeData.grain) + (r.incomplete ? " · incomplete" : ""),
    volumeEventName(r.event), volumeNumber(r.rows), r.flag || "",
  ].map(mdCell).join(" | ") + " |"));
  downloadBlob(md.join("\n"), slug + ".md", "text/markdown");
}
document.querySelectorAll("[data-volume-export]").forEach((btn) => {
  btn.addEventListener("click", () => {
    exportVolume(btn.getAttribute("data-volume-export"));
    btn.closest("details").removeAttribute("open");
  });
});
document.getElementById("copy-volume").addEventListener("click", async () => {
  if (!volumeData) return;
  const lines = [volumeHead().join("\t")];
  volumeExportRows().forEach((r) => lines.push([
    bucketLabel(r.bucket, volumeData.grain) + (r.incomplete ? " · incomplete" : ""),
    volumeEventName(r.event), volumeNumber(r.rows), r.flag || "",
  ].join("\t")));
  await navigator.clipboard.writeText(lines.join("\n") + "\n");
  flashCopied(document.getElementById("copy-volume"));
});
document.getElementById("volume-more").addEventListener("click", () => {
  volumeShowAll = true;
  renderVolume();
});
