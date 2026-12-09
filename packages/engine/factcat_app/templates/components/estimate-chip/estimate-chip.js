{#- The run toolbar's estimate: bytes the query would scan, with a gauge against the job cap.
    Requires: #run-estimate-wrap, #run-estimate, #run-estimate-bar, #run-estimate-fill, #bytes_cap_gb
    Provides: formatBytes, bytesLabel, setupCapBytes, estimateGauge, paintEstimate
    Used by: index.html, funnel.html, retention.html
-#}
function formatBytes(n) {
  if (n == null || n === "") return "";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let x = Number(n);
  let i = 0;
  while (x >= 1024 && i < units.length - 1) {
    x /= 1024;
    i += 1;
  }
  const digits = x >= 10 || i === 0 ? 0 : 1;
  return "~" + x.toFixed(digits) + "\u00a0" + units[i];
}
// An exact figure, so it drops formatBytes' "~". Forcing GB here printed a
// 50 MB cap as "0 GB"; unit choice has one owner and it is formatBytes.
function bytesLabel(n) {
  return formatBytes(n).replace("~", "");
}
// The bar needs a denominator, not necessarily a ceiling. With the cap off we
// gauge against the Setup cap so the warn/hot ladder keeps escalating - dropping
// the ceiling and the warning together left a plain grey byte count as the only
// signal on the largest queries, which is when the cue matters most.
function setupCapBytes() {
  const gb = parseFloat(document.getElementById("bytes_cap_gb").value);
  return gb > 0 ? Math.floor(gb * 1024 * 1024 * 1024) : null;   // 0 = unlimited
}
function estimateGauge(cap) {
  return cap != null ? cap : setupCapBytes();   // no ceiling still has a scale
}
// ``note`` names a share of the figure (a second job the run also starts).
function paintEstimate(bytes, cap, overCap, note) {
  const wrap = document.getElementById("run-estimate-wrap");
  const el = document.getElementById("run-estimate");
  const bar = document.getElementById("run-estimate-bar");
  const fill = document.getElementById("run-estimate-fill");
  const uncapped = cap == null;
  const gauge = estimateGauge(cap);
  wrap.hidden = false;
  bar.hidden = gauge == null;
  const frac = gauge ? bytes / gauge : 0;
  fill.style.width = gauge ? Math.min(100, Math.max(2, frac * 100)) + "%" : "0";
  wrap.classList.toggle("over-cap", !!overCap);
  wrap.classList.toggle("hot", !overCap && !!gauge && frac >= 0.25);
  wrap.classList.toggle("warn", !overCap && !!gauge && frac >= 0.05 && frac < 0.25);
  el.textContent = formatBytes(bytes)
    + (overCap && !uncapped ? " / " + bytesLabel(cap) + " cap" : "")
    + (uncapped ? " · cap off" : "");
  el.title = overCap
    ? "Over the job scan cap. Tick Override cap to run it anyway."
    : (uncapped
        ? ("Estimated bytes scanned (free dry run). Cap off while Override cap is "
           + "ticked" + (gauge ? "; the bar is against your " + bytesLabel(gauge) + " Setup cap." : "."))
        : "Estimated bytes scanned (free dry run). Cap " + bytesLabel(cap) + ".")
    + (note ? " " + note : "");
}