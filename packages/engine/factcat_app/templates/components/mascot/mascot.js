{#- The chart's empty state: one cat whose pose follows the query state (wait, running, empty, fail).
    Requires: setChartEmpty, #chart-empty, #waiting-cat, #empty-copy
    Provides: CAT, catKind, catGen, prefetchCat, stopCatMotion, setCatSrc, startIdleCat, startRunCat, buildRunDots, .empty-state, .run-dots, .cat-disc
    Used by: index.html, funnel.html, retention.html, reports.html, preferences.html
-#}
const CAT = {
  wait: "/static/waiting.jpg",
  blink: "/static/waiting-blink.jpg",
  glanceMid: "/static/waiting-glance-mid.jpg",
  glance: "/static/waiting-glance.jpg",
  sniff: "/static/empty-sniff.jpg",
  fail: "/static/unimpressed.jpg",
  run: [
    "/static/settled.jpg",
    "/static/running-reach.jpg",
    "/static/running-mid.jpg",
    "/static/running-almost.jpg",
    "/static/running-contact.jpg",
  ],
};
let catKind = "";
let catGen = 0;
let catTimer = 0;
function catReduceMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}
function prefetchCat() {
  [CAT.wait, CAT.blink, CAT.glanceMid, CAT.glance, CAT.sniff, CAT.fail].concat(CAT.run).forEach((src) => {
    const im = new Image();
    im.src = src;
  });
}
function stopCatMotion() {
  catGen += 1;
  if (catTimer) {
    clearTimeout(catTimer);
    catTimer = 0;
  }
}
function setCatSrc(src) {
  const img = document.getElementById("waiting-cat");
  if (img && img.getAttribute("src") !== src) img.setAttribute("src", src);
}
function catLater(gen, ms, fn) {
  catTimer = setTimeout(() => {
    if (gen !== catGen) return;
    fn();
  }, ms);
}
function idleGap() {
  return 8000 + Math.floor(Math.random() * 4000);
}
function playIdleBeat(glance) {
  const gen = catGen;
  if (catReduceMotion()) {
    setCatSrc(CAT.wait);
    return;
  }
  if (glance) {
    setCatSrc(CAT.glanceMid);
    catLater(gen, 160, () => {
      setCatSrc(CAT.glance);
      catLater(gen, 520, () => {
        setCatSrc(CAT.glanceMid);
        catLater(gen, 160, () => {
          setCatSrc(CAT.wait);
          catLater(gen, idleGap(), () => playIdleBeat(Math.random() < 0.45));
        });
      });
    });
  } else {
    setCatSrc(CAT.blink);
    catLater(gen, 180, () => {
      setCatSrc(CAT.wait);
      catLater(gen, idleGap(), () => playIdleBeat(Math.random() < 0.45));
    });
  }
}
function startIdleCat() {
  stopCatMotion();
  setCatSrc(CAT.wait);
  if (catReduceMotion()) return;
  const gen = catGen;
  catLater(gen, idleGap(), () => playIdleBeat(Math.random() < 0.45));
}
function buildRunDots() {
  const dots = document.createElement("span");
  dots.className = "run-dots";
  dots.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 3; i += 1) {
    const d = document.createElement("span");
    d.textContent = ".";
    dots.appendChild(d);
  }
  return dots;
}
function stepRunDots(gen, n) {
  const dots = document.querySelectorAll("#empty-copy .run-dots span");
  dots.forEach((d, i) => d.classList.toggle("on", i < n));
  catLater(gen, 550, () => stepRunDots(gen, n >= 3 ? 1 : n + 1));
}
function startRunCat() {
  stopCatMotion();
  const gen = catGen;
  const frames = CAT.run;
  let i = 0;
  let dir = 1;
  setCatSrc(frames[0]);
  if (catReduceMotion()) {
    stepRunDots(gen, 1);
    return;
  }
  function step() {
    if (gen !== catGen) return;
    i += dir;
    if (i >= frames.length - 1) dir = -1;
    if (i <= 0) dir = 1;
    setCatSrc(frames[i]);
    catTimer = setTimeout(step, 280);
  }
  catTimer = setTimeout(step, 280);
}