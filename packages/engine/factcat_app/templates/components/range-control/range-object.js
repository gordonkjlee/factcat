// A report screen saves the range as one object of its own, never the Events
// range keys, holding only the keys its mode reads.
function savedRangeKeys(r) {
  const out = Object.assign({range_mode: "last", range_n: 30, range_unit: "day"}, r || {});
  // A missing include follows the unit as the run does; the control seeds a day range from exclude_current.
  const on = (v) => [true, "true", "on", "1", 1].includes(v);
  const inc = out.include_current;
  if (inc != null && inc !== "") out.include_current = on(inc);
  else if ("exclude_current" in out) out.include_current = !on(out.exclude_current);
  else out.include_current = !["week", "month", "quarter", "year"].includes(String(out.range_unit).toLowerCase());
  out.exclude_current = !out.include_current;
  return out;
}
// The control's inputs carry Events' field names; a report screen posts its range as the object only.
const RANGE_FIELDS = ["range_mode", "range_n", "range_unit", "include_current", "exclude_current",
  "custom_kind", "start_date", "end_date", "rel_start_n", "rel_end_n"];
function withoutRangeFields(d) {
  RANGE_FIELDS.forEach((k) => { delete d[k]; });
  return d;
}
function readRange() {
  const mode = rangeModeEl.value || "last";
  if (mode === "custom") {
    const out = {range_mode: "custom", range_unit: "day", custom_kind: customKindEl.value || "absolute"};
    if (out.custom_kind === "relative") {
      out.rel_start_n = Number(document.getElementById("rel_start_n").value);
      out.rel_end_n = Number(document.getElementById("rel_end_n").value);
    } else {
      out.start_date = startDateEl.value;
      out.end_date = endDateEl.value;
    }
    return out;
  }
  if (mode === "last") {
    return {range_mode: "last", range_n: Number(rangeNEl.value) || 30,
      range_unit: rangeUnitEl.value || "day", include_current: includeCurrentEl.checked};
  }
  return {range_mode: mode, range_unit: rangeUnitEl.value || "day"};
}
function rangeIncomplete(r) {
  if (r.range_mode !== "custom") return "";
  if (r.custom_kind === "relative") {
    return Number.isInteger(r.rel_start_n) && Number.isInteger(r.rel_end_n) && r.rel_start_n >= r.rel_end_n
      ? "" : "Relative dates count back from 0, the start at least the end";
  }
  return r.start_date && r.end_date ? "" : "Pick a start and end date";
}
