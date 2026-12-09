{#- Events' date range: presets per grain, Last N, Include today, Custom (specific or relative); funnel and retention save it as their own object.
    Requires: currentGrain, saved, form, #week_start, range_label, rng
    Context: none
    Provides: GRAIN_DEFAULTS, RANGE_PRESETS, rangeByGrain, rangeChoiceEl, rangeModeEl, rangeUnitEl, includeCurrentEl, fillRangeOptions, choiceFromSaved, saveRangeForGrain, applyRangeChoice, syncCustomKind, snapCustomDates, seedRangeChoice, onRangeChoiceChange, onEdit, isCyclicGrain, #range_choice, #range-last, #range-include, #custom-range
    Used by: index.html, funnel.html, retention.html
-#}
function fillRangeOptions(grain, selected) {
  rangeChoiceEl.innerHTML = "";
  let group = null;
  for (const item of RANGE_PRESETS[grain] || RANGE_PRESETS.day) {
    if (item.group != null) {
      if (!item.group) {
        group = null;
        continue;
      }
      group = document.createElement("optgroup");
      group.label = item.group;
      rangeChoiceEl.appendChild(group);
      continue;
    }
    const opt = document.createElement("option");
    opt.value = item.value;
    opt.textContent = item.label;
    (group || rangeChoiceEl).appendChild(opt);
  }
  if (selected && [...rangeChoiceEl.options].some((o) => o.value === selected)) {
    rangeChoiceEl.value = selected;
  }
}
function rangeWindowUnit(grain) {
  if (grain === "hour" || grain === "hour_of_day") return "day";
  if (grain === "day_of_week") return "week";
  return grain;
}
function isCyclicGrain(grain) {
  return grain === "day_of_week" || grain === "hour_of_day";
}
function canPickRangeUnit(grain) {
  return isCyclicGrain(grain);
}
function includeDefaultForUnit(unit) {
  return unit === "day" || unit === "hour";
}
function includeLabelForUnit(unit) {
  return INCLUDE_LABEL[unit] || "Include today";
}
function calendarUnit(unit, fallback) {
  return RANGE_UNITS.includes(unit) ? unit : fallback;
}
function presetsFor(grain) {
  return (RANGE_PRESETS[grain] || RANGE_PRESETS.day).filter((p) => p.value);
}
function choiceFromSaved(grain) {
  const defs = GRAIN_DEFAULTS[grain] || GRAIN_DEFAULTS.day;
  const mode = saved.range_mode || "last";
  const n = String(saved.range_n || defs.n);
  const unit = saved.range_unit || rangeWindowUnit(grain);
  const presets = presetsFor(grain);
  if (mode === "custom") return "custom";
  if (mode === "this" || mode === "previous") {
    const v = mode + ":" + unit;
    if (presets.some((p) => p.value === v)) return v;
    return defs.choice;
  }
  if (mode === "last") {
    const named = "last:" + n + ":" + unit;
    if (presets.some((p) => p.value === named)) return named;
    return "last:n";
  }
  return defs.choice;
}
function saveRangeForGrain(grain) {
  rangeByGrain[grain] = {
    choice: rangeChoiceEl.value || GRAIN_DEFAULTS[grain].choice,
    n: Number(rangeNEl.value) || GRAIN_DEFAULTS[grain].n,
    unit: rangeUnitEl.value || rangeWindowUnit(grain),
    includeCurrent: includeCurrentEl.checked,
  };
}
function setLastNUnitVisible(showSelect, unit) {
  rangeNUnitSelect.hidden = !showSelect;
  rangeNUnitSpan.hidden = showSelect;
  if (showSelect) {
    rangeNUnitSelect.value = unit;
  } else {
    rangeNUnitSpan.textContent = UNIT_LABEL[unit] || "days";
  }
}
function applyRangeChoice() {
  const grain = currentGrain();
  const defs = GRAIN_DEFAULTS[grain] || GRAIN_DEFAULTS.day;
  const windowUnit = rangeWindowUnit(grain);
  const choice = rangeChoiceEl.value || defs.choice;
  const lastN = choice === "last:n";
  const lastNamed = choice.startsWith("last:") && choice !== "last:n";
  const custom = choice === "custom";
  const pickUnit = canPickRangeUnit(grain);
  customRangeEl.hidden = !custom;
  rangeLastEl.hidden = !lastN;
  if (custom) {
    rangeModeEl.value = "custom";
    if (pickUnit) {
      rangeUnitEl.value = calendarUnit(rangeUnitEl.value, windowUnit);
    } else {
      rangeUnitEl.value = windowUnit;
    }
    rangeIncludeEl.hidden = true;
    setLastNUnitVisible(false, rangeUnitEl.value);
    syncCustomKind();
    snapCustomDates();
    saveRangeForGrain(grain);
    return;
  }
  if (lastN) {
    rangeModeEl.value = "last";
    const stored = rangeByGrain[grain] || {};
    const unit = pickUnit
      ? calendarUnit(stored.unit || rangeUnitEl.value, windowUnit)
      : windowUnit;
    rangeUnitEl.value = unit;
    setLastNUnitVisible(pickUnit, unit);
    includeCurrentLabel.textContent = includeLabelForUnit(unit);
    rangeIncludeEl.hidden = false;
    includeCurrentEl.checked = stored.includeCurrent;
    saveRangeForGrain(grain);
    return;
  }
  const parts = choice.split(":");
  if (parts[0] === "last") {
    rangeModeEl.value = "last";
    rangeNEl.value = parts[1];
    rangeUnitEl.value = parts[2] || windowUnit;
    setLastNUnitVisible(false, rangeUnitEl.value);
    includeCurrentLabel.textContent = includeLabelForUnit(rangeUnitEl.value);
    rangeIncludeEl.hidden = false;
    includeCurrentEl.checked = rangeByGrain[grain].includeCurrent;
    saveRangeForGrain(grain);
    return;
  }
  rangeModeEl.value = parts[0];
  rangeUnitEl.value = parts[1] || windowUnit;
  rangeIncludeEl.hidden = true;
  setLastNUnitVisible(false, rangeUnitEl.value);
  saveRangeForGrain(grain);
}
function isoDate(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return y + "-" + m + "-" + day;
}
function parseIsoDate(value) {
  if (!value) return null;
  const p = value.split("-").map(Number);
  if (p.length !== 3 || p.some((n) => Number.isNaN(n))) return null;
  const d = new Date(2000, p[1] - 1, p[2]);
  // The constructor reads a year under 100 as 19xx.
  d.setFullYear(p[0]);
  return d;
}
function grainStart(d, grain) {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const snap = (grain === "week" || grain === "month") ? grain : "day";
  if (snap === "day") return x;
  if (snap === "month") return new Date(x.getFullYear(), x.getMonth(), 1);
  const want = document.getElementById("week_start").value === "sunday" ? 0 : 1;
  const delta = (x.getDay() - want + 7) % 7;
  x.setDate(x.getDate() - delta);
  return x;
}
function grainEndInclusive(d, grain) {
  const start = grainStart(d, grain);
  const snap = (grain === "week" || grain === "month") ? grain : "day";
  if (snap === "day") return start;
  if (snap === "week") return new Date(start.getFullYear(), start.getMonth(), start.getDate() + 6);
  return new Date(start.getFullYear(), start.getMonth() + 1, 0);
}
function syncCustomKind() {
  const rel = customKindEl.value === "relative";
  customAbsoluteEl.hidden = rel;
  customRelativeEl.hidden = !rel;
  const grain = currentGrain();
  const windowUnit = rangeWindowUnit(grain);
  const pick = canPickRangeUnit(grain);
  const unit = pick
    ? calendarUnit(rangeUnitEl.value, windowUnit)
    : windowUnit;
  rangeUnitEl.value = unit;
  relUnitSelect.hidden = !pick;
  relUnitLabel.hidden = pick;
  if (pick) {
    relUnitSelect.value = unit;
  } else {
    relUnitLabel.textContent = (UNIT_LABEL[unit] || "days") + " ago";
  }
  const noun = GRAIN_NOUN[grain] || "this period";
  customRelativeEl.title = "0 = " + (pick ? (UNIT_LABEL[unit] ? "this " + unit : noun) : noun) + ".";
}
function snapCustomDates() {
  if (customKindEl.value === "relative") return;
  const grain = currentGrain();
  const start = parseIsoDate(startDateEl.value);
  const end = parseIsoDate(endDateEl.value);
  // A year still being typed (0002, 0020, 0202) is left as it is.
  if (!start || !end || start.getFullYear() < 1000 || end.getFullYear() < 1000) {
    customSnapHint.hidden = true;
    return;
  }
  const snappedStart = grainStart(start, grain);
  const snappedEnd = grainEndInclusive(end, grain);
  const s = isoDate(snappedStart);
  const e = isoDate(snappedEnd);
  startDateEl.value = s;
  endDateEl.value = e;
  if (grain === "day" || grain === "hour" || isCyclicGrain(grain)) {
    customSnapHint.hidden = true;
    return;
  }
  customSnapHint.hidden = false;
  customSnapHint.textContent = "Snapped to " + grain + "s " + s + " – " + e + ".";
}
function seedRangeChoice() {
  const grain = currentGrain();
  const unit = saved.range_unit || "day";
  const mode = saved.range_mode || "last";
  const windowUnit = rangeWindowUnit(grain);
  const coarserThis = (mode === "this" || mode === "previous")
    && (GRAIN_RANK[unit] || 0) >= (GRAIN_RANK[windowUnit] || 0);
  const cyclicSaved = isCyclicGrain(grain) && RANGE_UNITS.includes(unit);
  if (mode === "custom" || unit === grain || unit === windowUnit || coarserThis || cyclicSaved) {
    rangeByGrain[grain] = {
      choice: choiceFromSaved(grain),
      n: Number(saved.range_n) || GRAIN_DEFAULTS[grain].n,
      unit: unit,
      includeCurrent: (grain === "day" || grain === "hour" || grain === "hour_of_day")
        ? !!(saved.include_current || !saved.exclude_current)
        : !!saved.include_current,
    };
  }
  const state = rangeByGrain[grain];
  fillRangeOptions(grain, state.choice);
  rangeNEl.value = state.n;
  if (state.unit) rangeUnitEl.value = state.unit;
  includeCurrentEl.checked = state.includeCurrent;
  applyRangeChoice();
}
let activeGrain = currentGrain();
function onRangeChoiceChange() {
  const grain = currentGrain();
  const choice = rangeChoiceEl.value || "";
  const parts = choice.split(":");
  if (parts[0] === "last") {
    const unit = parts[2] || (choice === "last:n"
      ? calendarUnit(rangeByGrain[grain].unit || rangeUnitEl.value, rangeWindowUnit(grain))
      : rangeWindowUnit(grain));
    const prevUnit = rangeByGrain[grain].unit || rangeUnitEl.value;
    if (unit !== prevUnit) {
      includeCurrentEl.checked = includeDefaultForUnit(unit);
      rangeByGrain[grain].includeCurrent = includeCurrentEl.checked;
    }
    if (parts[2]) rangeByGrain[grain].unit = parts[2];
  }
  applyRangeChoice();
}
// A control stores its value on "input" as well: that fires first, and the
// form's own "input" listener reads the range and writes it back.
function onEdit(el, fn) {
  el.addEventListener("input", fn);
  el.addEventListener("change", fn);
}
onEdit(rangeChoiceEl, onRangeChoiceChange);
onEdit(includeCurrentEl, () => saveRangeForGrain(currentGrain()));
onEdit(rangeNEl, () => saveRangeForGrain(currentGrain()));
onEdit(rangeNUnitSelect, () => {
  rangeUnitEl.value = rangeNUnitSelect.value;
  includeCurrentLabel.textContent = includeLabelForUnit(rangeUnitEl.value);
  includeCurrentEl.checked = includeDefaultForUnit(rangeUnitEl.value);
  saveRangeForGrain(currentGrain());
});
onEdit(relUnitSelect, () => {
  rangeUnitEl.value = relUnitSelect.value;
  syncCustomKind();
  saveRangeForGrain(currentGrain());
});
// A date field fires "change" for each part typed, so the snap waits until the field is left.
function snapOnLeave(el) {
  // The hint names the dates as last snapped, which a date being typed no longer is.
  el.addEventListener("input", () => { customSnapHint.hidden = true; });
  el.addEventListener("blur", () => {
    const before = startDateEl.value + " " + endDateEl.value;
    snapCustomDates();
    if (startDateEl.value + " " + endDateEl.value !== before) {
      form.dispatchEvent(new Event("change", { bubbles: true }));
    }
  });
}
snapOnLeave(startDateEl);
snapOnLeave(endDateEl);
onEdit(customKindEl, () => { syncCustomKind(); snapCustomDates(); saveRangeForGrain(currentGrain()); });
