function chartExportCanvas(scale, transparent) {
  const src = chart.canvas;
  const cssW = src.clientWidth || src.width;
  const cssH = src.clientHeight || src.height;
  const off = document.createElement("canvas");
  off.width = Math.round(cssW * scale);
  off.height = Math.round(cssH * scale);
  const g = off.getContext("2d");
  if (!transparent) {
    g.fillStyle = getComputedStyle(document.querySelector(".pane-chart")).backgroundColor;
    g.fillRect(0, 0, off.width, off.height);
  }
  g.drawImage(src, 0, 0, off.width, off.height);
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
