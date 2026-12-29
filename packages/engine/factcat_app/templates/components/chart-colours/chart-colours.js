{#- The colours a chart is drawn in, read from the page's tokens, and when to draw it again because they changed.
    Requires: #chart
    Provides: cssToken, paintedHex, chartFurniture, onChartColours
    Used by: index.html, funnel.html, retention.html
-#}
// Read off the canvas, not the page: in forced colours base.html gives a canvas its own values.
function cssToken(name, fallback) {
  const value = getComputedStyle(document.getElementById("chart")).getPropertyValue(name).trim() || fallback;
  return value.startsWith("#") ? value : paintedHex(value);
}
// In forced colours a token is a system colour or a mix of two, which a canvas and Chart.js cannot read.
function paintedHex(value) {
  const probe = document.body.appendChild(document.createElement("i"));
  probe.style.cssText = "display: none; forced-color-adjust: none; color: " + value;
  const g = document.createElement("canvas").getContext("2d");
  g.fillStyle = getComputedStyle(probe).color;
  probe.remove();
  g.fillRect(0, 0, 1, 1);
  return "#" + [...g.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v.toString(16).padStart(2, "0")).join("");
}
function chartFurniture() {
  return {
    ink: cssToken("--fc-ink", "#1C1917"),
    paper: cssToken("--fc-paper", "#F4EFE6"),
    snow: cssToken("--fc-snow", "#FFFCF7"),
    line: cssToken("--fc-line", "#E6DCCF"),
    ochre: cssToken("--fc-ochre", "#C4841D"),
    slate: cssToken("--fc-slate", "#5C6B73"),
  };
}
// The browser repaints the page when the system's colours change; a canvas has to be drawn again.
function onChartColours(redraw) {
  const now = () => Object.values(chartFurniture()).join();
  let drawn = now();
  const check = () => {
    const next = now();
    if (next === drawn) return;
    drawn = next;
    redraw();
  };
  ["(forced-colors: active)", "(prefers-color-scheme: dark)"].forEach((q) => window.matchMedia(q).addEventListener("change", check));
  // One contrast theme to another fires neither.
  window.addEventListener("focus", check);
}
