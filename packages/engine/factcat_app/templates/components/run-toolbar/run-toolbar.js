{#- The sticky results toolbar: its fields, the estimate chip and Run, and Run's running dots.
    Requires: buildRunDots
    Context: mapping_ready
    Provides: startRunButtonDots, stopRunButtonDots, #run-row, #run, #override_cap, #cap-override, .results-toolbar, .toolbar-field, .results
    Used by: index.html, funnel.html, retention.html
-#}
let runBtnTimer = 0;
function startRunButtonDots() {
  const btn = document.getElementById("run");
  btn.textContent = "Running";
  btn.appendChild(buildRunDots());
  let n = 1;
  const step = () => {
    btn.querySelectorAll(".run-dots span").forEach((d, i) => d.classList.toggle("on", i < n));
    n = n >= 3 ? 1 : n + 1;
    runBtnTimer = setTimeout(step, 550);
  };
  step();
}
function stopRunButtonDots() {
  clearTimeout(runBtnTimer);
  runBtnTimer = 0;
}
