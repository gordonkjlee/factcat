{#- The sticky results toolbar: its fields, the estimate chip and Run, and Run's running dots.
    Requires: buildRunDots
    Context: mapping_ready
    Provides: startRunButtonDots, stopRunButtonDots, NO_ANSWER, RUN_REFUSED, SETUP_UNFINISHED, #run-row, #run, #override_cap, #cap-override, .results-toolbar, .toolbar-field, .results
    Used by: index.html, funnel.html, retention.html
-#}
// The server's sentences for a run that got no answer, and for a refusal that is only SQL.
const NO_ANSWER = {{ run_copy.no_answer|tojson }};
const RUN_REFUSED = {{ run_copy.refused|tojson }};
// A report screen's own gate before it asks the server anything.
const SETUP_UNFINISHED = "Setup is not finished: it needs a table, an id column and a time column.";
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
