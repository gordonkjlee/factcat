{#- A report screen's date range, saved as that screen's own object; the page labels it with range_label.
    Requires: range_label
    Provides: choiceFromSaved, syncRangeChrome, readRange, #range_choice, #range-last, #range_n, #custom-range, #start_date, #end_date
    Used by: funnel.html, retention.html
-#}
// The range picker a report screen saves as one object (its own key, never
// the Events range keys).
function choiceFromSaved(r) {
  const mode = r.range_mode || "last";
  if (mode === "custom") return "custom";
  if (mode === "this" || mode === "previous") return mode + ":" + (r.range_unit || "day");
  const named = "last:" + (r.range_n || 30) + ":day";
  return [...document.getElementById("range_choice").options].some((o) => o.value === named) ? named : "last:n";
}
function syncRangeChrome() {
  const choice = document.getElementById("range_choice").value;
  document.getElementById("range-last").hidden = choice !== "last:n";
  document.getElementById("custom-range").hidden = choice !== "custom";
}
function readRange() {
  const choice = document.getElementById("range_choice").value || "last:30:day";
  if (choice === "custom") {
    return {
      range_mode: "custom",
      range_unit: "day",
      custom_kind: "absolute",
      start_date: document.getElementById("start_date").value,
      end_date: document.getElementById("end_date").value,
    };
  }
  if (choice === "last:n") {
    return {
      range_mode: "last",
      range_n: Number(document.getElementById("range_n").value) || 30,
      range_unit: "day",
      include_current: true,
    };
  }
  const parts = choice.split(":");
  if (parts[0] === "last") {
    return {range_mode: "last", range_n: Number(parts[1]), range_unit: "day", include_current: true};
  }
  return {range_mode: parts[0], range_unit: parts[1]};
}
