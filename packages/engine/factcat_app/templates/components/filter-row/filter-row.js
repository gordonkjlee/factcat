{#- One filter on a report card: column (with its type), operator, and a value input that follows the
    column's type (number, date with date parts and period pickers, time, list pills, JSON key, SQL).
    Requires: FILTER_UI, filterColumns, filterChanged, filterRemoved, isJsonColumn, filterEventTime, t, tHtml, thousandChar, decimalChar, applySeps, #week_start
    Provides: ensureOption, filterOpKind, addFilterControl, addFilterLine, syncFilterLine, readFilterLine, .filter-line
    Used by: index.html, funnel.html, retention.html
-#}
// The page's hooks: filterColumns() lists the {name, type} the row may offer;
// filterChanged() follows an edit, filterRemoved() a row or pill taken away;
// isJsonColumn(name); filterEventTime() names the timestamp column.
const CUSTOM_FILTER = "__expr__";
let filterListSeq = 0;
function ensureOption(sel, value) {
  if (!value) return;
  if (![...sel.options].some((o) => o.value === value)) {
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = value;
    sel.appendChild(opt);
  }
  sel.value = value;
  sel.hidden = false;
}
function canonNumber(token) {
  let raw = String(token || "").trim();
  if (!raw) return raw;
  if (/^-?[0-9]+(?:\.[0-9]+)?$/.test(raw)) return raw;
  const thou = thousandChar();
  const dec = decimalChar();
  if (thou) raw = raw.split(thou).join("");
  if (dec !== ".") raw = raw.split(dec).join(".");
  return raw;
}
function displayNumberToken(token) {
  const raw = String(token || "").trim();
  if (!raw) return raw;
  const canon = /^-?[0-9]+(?:\.[0-9]+)?$/.test(raw) ? raw : canonNumber(raw);
  if (!/^-?[0-9]+(?:\.[0-9]+)?$/.test(canon)) return raw;
  return applySeps(canon);
}
// The add control sits in the host under the event it filters; new rows go above it.
function addFilterControl(host) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "linkish add-card-filter";
  btn.innerHTML = tHtml("add_filter");
  btn.addEventListener("click", () => {
    addFilterLine(host).querySelector(".filter-column").focus();
    filterChanged();
  });
  host.appendChild(btn);
  return btn;
}
function filterFamilyOf(type, json) {
  if (json) return "string";
  const fam = FILTER_UI.type_family[String(type || "").toUpperCase()];
  if (fam) return fam;
  return type ? "other" : "string";
}
function filterOpKind(op) {
  return (FILTER_UI.ops[op] || {}).value || "one";
}
function defaultCaseSensitive(op) {
  return (FILTER_UI.exact_string_ops || []).indexOf(op) !== -1;
}
function orderedWeekdays() {
  const names = (FILTER_UI.weekdays || []).slice();
  if (!names.length) return names;
  const sun = (document.getElementById("week_start") || {}).value === "sunday";
  if (!sun) return names;
  const sunday = names[names.length - 1];
  return [sunday].concat(names.slice(0, -1));
}
function fillDateParts(sel, family, current) {
  const parts = (FILTER_UI.date_parts || []).filter((p) => !p.hour || family === "timestamp");
  const keep = parts.some((p) => p.id === current) ? current : "";
  sel.innerHTML = "";
  let groupEl = null;
  let groupName = null;
  parts.forEach((p) => {
    const opt = document.createElement("option");
    opt.value = p.id;
    opt.textContent = !p.id ? (family === "date" ? "The date" : "The timestamp") : p.label;
    const g = p.group || "";
    if (g) {
      if (groupName !== g) {
        groupName = g;
        groupEl = document.createElement("optgroup");
        groupEl.label = g;
        sel.appendChild(groupEl);
      }
      groupEl.appendChild(opt);
    } else {
      sel.appendChild(opt);
      groupEl = null;
      groupName = null;
    }
  });
  sel.value = keep;
  return keep;
}
function matchDisplayName(names, current) {
  const raw = String(current || "").trim();
  if (!raw) return names[0] || "";
  const exact = names.find((n) => n.toLowerCase() === raw.toLowerCase());
  if (exact) return exact;
  const pre = names.find((n) =>
    n.toLowerCase().startsWith(raw.toLowerCase()) || raw.toLowerCase().startsWith(n.toLowerCase())
  );
  return pre || names[0] || "";
}
function fillEnumSelect(sel, names, current) {
  const keep = matchDisplayName(names, current);
  sel.innerHTML = "";
  names.forEach((name) => {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    sel.appendChild(opt);
  });
  sel.value = keep;
  return keep;
}
function pad2(n) {
  return String(n).padStart(2, "0");
}
function isoDateUTC(d) {
  return d.getUTCFullYear() + "-" + pad2(d.getUTCMonth() + 1) + "-" + pad2(d.getUTCDate());
}
function weekStartsSunday() {
  return (document.getElementById("week_start") || {}).value === "sunday";
}
function dateFromYearWeek(year, week) {
  year = Number(year);
  week = Number(week);
  if (!year || !week) return "";
  if (!weekStartsSunday()) {
    const jan4 = new Date(Date.UTC(year, 0, 4));
    const dow = jan4.getUTCDay() || 7;
    const monday = new Date(jan4);
    monday.setUTCDate(jan4.getUTCDate() - (dow - 1) + (week - 1) * 7);
    return isoDateUTC(monday);
  }
  const jan1 = new Date(Date.UTC(year, 0, 1));
  const start = new Date(jan1);
  start.setUTCDate(1 - jan1.getUTCDay() + (week - 1) * 7);
  return isoDateUTC(start);
}
function yearWeekFromIso(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return { year: "", week: "" };
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  if (!weekStartsSunday()) {
    const tmp = new Date(d);
    tmp.setUTCDate(tmp.getUTCDate() + 4 - (tmp.getUTCDay() || 7));
    const yearStart = new Date(Date.UTC(tmp.getUTCFullYear(), 0, 1));
    const week = Math.ceil((((tmp - yearStart) / 86400000) + 1) / 7);
    return { year: String(tmp.getUTCFullYear()), week: String(week) };
  }
  const year = d.getUTCFullYear();
  const jan1 = new Date(Date.UTC(year, 0, 1));
  const start = new Date(jan1);
  start.setUTCDate(1 - jan1.getUTCDay());
  const week = Math.floor((d - start) / 86400000 / 7) + 1;
  return { year: String(year), week: String(week) };
}
function isoFromQuarter(year, q) {
  year = String(year || "").trim();
  q = Number(q);
  if (!year || !q) return "";
  return year + "-" + pad2((q - 1) * 3 + 1) + "-01";
}
function quarterFromIso(iso) {
  const m = /^(\d{4})-(\d{2})/.exec(iso || "");
  if (!m) return { year: "", q: "1" };
  return { year: m[1], q: String(Math.floor((Number(m[2]) - 1) / 3) + 1) };
}
function fillQuarterSelect(sel) {
  if (!sel || sel.options.length) return;
  [1, 2, 3, 4].forEach((q) => {
    const opt = document.createElement("option");
    opt.value = String(q);
    opt.textContent = "Q" + q;
    sel.appendChild(opt);
  });
}
function seedPeriodInputs(row, iso, isoTo) {
  if (iso && /^\d{4}-\d{2}/.test(iso)) {
    row.querySelector(".filter-month").value = iso.slice(0, 7);
    const w = yearWeekFromIso(iso.length === 7 ? iso + "-01" : iso);
    row.querySelector(".filter-week-year").value = w.year;
    row.querySelector(".filter-week-n").value = w.week;
    const q = quarterFromIso(iso);
    row.querySelector(".filter-quarter-year").value = q.year;
    row.querySelector(".filter-quarter-q").value = q.q;
  }
  if (isoTo && /^\d{4}-\d{2}/.test(isoTo)) {
    row.querySelector(".filter-month-to").value = isoTo.slice(0, 7);
    const w = yearWeekFromIso(isoTo.length === 7 ? isoTo + "-01" : isoTo);
    row.querySelector(".filter-week-year-to").value = w.year;
    row.querySelector(".filter-week-n-to").value = w.week;
    const q = quarterFromIso(isoTo);
    row.querySelector(".filter-quarter-year-to").value = q.year;
    row.querySelector(".filter-quarter-q-to").value = q.q;
  }
}
function periodValueIso(row, to) {
  const partId = row.querySelector(".filter-part").value;
  const meta = (FILTER_UI.date_parts || []).find((p) => p.id === partId);
  const picker = meta && meta.picker;
  const s = to ? "-to" : "";
  if (picker === "month") {
    const m = (row.querySelector(to ? ".filter-month-to" : ".filter-month").value || "").trim();
    return m ? m + "-01" : "";
  }
  if (picker === "week") {
    return dateFromYearWeek(
      row.querySelector(to ? ".filter-week-year-to" : ".filter-week-year").value,
      row.querySelector(to ? ".filter-week-n-to" : ".filter-week-n").value
    );
  }
  if (picker === "quarter") {
    return isoFromQuarter(
      row.querySelector(to ? ".filter-quarter-year-to" : ".filter-quarter-year").value,
      row.querySelector(to ? ".filter-quarter-q-to" : ".filter-quarter-q").value
    );
  }
  return "";
}
function fillFilterOps(sel, family, current) {
  const ids = FILTER_UI.families[family] || FILTER_UI.families.other;
  const keep = ids.indexOf(current) !== -1 ? current : ids[0];
  sel.innerHTML = "";
  ids.forEach((id) => {
    const opt = document.createElement("option");
    opt.value = id;
    const numericLabel = family === "numeric" && FILTER_UI.numeric_op_labels
      && FILTER_UI.numeric_op_labels[id];
    opt.textContent = numericLabel || (FILTER_UI.ops[id] && FILTER_UI.ops[id].label) || id;
    sel.appendChild(opt);
  });
  sel.value = keep;
  return keep;
}
function splitFilterTokens(raw) {
  return String(raw || "").replace(/\n/g, ",").split(",").map((s) => s.trim()).filter(Boolean);
}
function pillValues(row) {
  const pills = [...row.querySelectorAll(".filter-pill")].map((el) => el.dataset.value || "");
  const draft = splitFilterTokens((row.querySelector(".filter-pills-input") || {}).value || "");
  const seen = new Set();
  const out = [];
  pills.concat(draft).forEach((tok) => {
    if (!tok || seen.has(tok)) return;
    seen.add(tok);
    out.push(tok);
  });
  return out;
}
function addFilterPill(row, token) {
  const raw = String(token || "").trim();
  if (!raw) return;
  const numeric = row.dataset.family === "numeric";
  const stored = numeric ? canonNumber(raw) : raw;
  const shown = numeric ? displayNumberToken(stored) : raw;
  const host = row.querySelector(".filter-pills");
  const input = row.querySelector(".filter-pills-input");
  if ([...host.querySelectorAll(".filter-pill")].some((el) => el.dataset.value === stored)) return;
  const pill = document.createElement("span");
  pill.className = "filter-pill";
  pill.dataset.value = stored;
  const label = document.createElement("span");
  label.textContent = shown;
  label.title = shown;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", "Remove " + shown);
  btn.textContent = "×";
  btn.addEventListener("click", () => {
    pill.remove();
    filterChanged();
    filterRemoved();
  });
  pill.appendChild(label);
  pill.appendChild(btn);
  host.insertBefore(pill, input);
}
function addPillsFromText(row, raw) {
  splitFilterTokens(raw).forEach((tok) => addFilterPill(row, tok));
}
function bindFilterPills(row) {
  const input = row.querySelector(".filter-pills-input");
  function commit() {
    addPillsFromText(row, input.value);
    input.value = "";
  }
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      commit();
      filterChanged();
      return;
    }
    if (e.key === "Backspace" && !input.value) {
      const last = row.querySelector(".filter-pill:last-of-type");
      if (last) {
        last.remove();
        filterChanged();
      }
    }
  });
  input.addEventListener("paste", (e) => {
    const text = (e.clipboardData && e.clipboardData.getData("text")) || "";
    if (!splitFilterTokens(text).length || (splitFilterTokens(text).length === 1 && !/[,\n]/.test(text))) return;
    e.preventDefault();
    addPillsFromText(row, text);
    filterChanged();
  });
  input.addEventListener("blur", () => {
    if (!(input.value || "").trim()) return;
    commit();
    filterChanged();
  });
}
function filterColumnOptions() {
  return (filterColumns() || [])
    .filter((c) => c && (c.name || c))
    .map((c) => (typeof c === "string" ? { value: c, label: c, type: "" } : {
      value: c.name,
      label: c.type ? c.name + " (" + c.type + ")" : c.name,
      type: String(c.type || "").toUpperCase(),
    }));
}
function paintFilterColumns(sel, items, selected, blankLabel) {
  const cur = selected || sel.value;
  sel.innerHTML = "";
  if (!items.length && !blankLabel) {
    sel.hidden = true;
    return;
  }
  const ranked = [...items].sort((a, b) => {
    const ka = String(a.value).toLowerCase();
    const kb = String(b.value).toLowerCase();
    if (ka < kb) return -1;
    if (ka > kb) return 1;
    return 0;
  });
  if (blankLabel) {
    const blank = document.createElement("option");
    blank.value = "";
    blank.textContent = blankLabel;
    sel.appendChild(blank);
  }
  for (const item of ranked) {
    const opt = document.createElement("option");
    opt.value = item.value;
    opt.textContent = item.label;
    opt.dataset.type = item.type || "";
    sel.appendChild(opt);
  }
  if (cur && [...sel.options].some((o) => o.value === cur)) sel.value = cur;
  else if (!blankLabel && sel.options.length) sel.selectedIndex = 0;
  sel.hidden = false;
}
function syncFilterLine(row) {
  const colSel = row.querySelector(".filter-column");
  const cur = colSel.value;
  const cols = filterColumnOptions();
  paintFilterColumns(
    colSel,
    cols,
    cur === CUSTOM_FILTER ? "" : cur,
    cur ? "" : "Choose a filter\u2026"
  );
  if (![...colSel.options].some((o) => o.value === CUSTOM_FILTER)) {
    const custom = document.createElement("option");
    custom.value = CUSTOM_FILTER;
    custom.textContent = t("sql_expr_ellipsis");
    colSel.appendChild(custom);
  }
  if (cur && cur !== CUSTOM_FILTER) ensureOption(colSel, cur);
  if (cur === CUSTOM_FILTER) colSel.value = CUSTOM_FILTER;
  const json = cur && cur !== CUSTOM_FILTER && (
    isJsonColumn(cur) || !!(row.querySelector(".filter-json").value && cur)
  );
  const expr = cur === CUSTOM_FILTER;
  const opt = colSel.selectedOptions[0];
  const type = (opt && opt.dataset.type) || "";
  const eventTime = cur && cur === filterEventTime();
  let family = expr ? "string" : filterFamilyOf(type, json);
  if (!expr && eventTime && !json) family = "timestamp";
  const partSel = row.querySelector(".filter-part");
  const showPart = !expr && (family === "date" || family === "timestamp");
  partSel.hidden = !showPart;
  if (showPart) {
    const partId = fillDateParts(partSel, family, partSel.value);
    const meta = (FILTER_UI.date_parts || []).find((p) => p.id === partId);
    if (meta && meta.family) family = meta.family;
  }
  const opSel = row.querySelector(".filter-op");
  const op = fillFilterOps(opSel, family, opSel.value);
  const kind = filterOpKind(op);
  const none = kind === "none";
  const list = kind === "list";
  const two = kind === "two";
  const partMetaEarly = showPart
    ? (FILTER_UI.date_parts || []).find((p) => p.id === partSel.value)
    : null;
  const picker = (partMetaEarly && partMetaEarly.picker) || "";
  const periodPicker = picker === "week" || picker === "month" || picker === "quarter";
  const ts = !expr && !none && family === "timestamp";
  const dateFam = !expr && !none && (family === "date" || family === "timestamp") && !periodPicker;
  const timeFam = !expr && !none && family === "time";
  const numFam = !expr && !none && !list && family === "numeric";
  const enumNames = family === "weekday" ? orderedWeekdays()
    : (family === "monthname" ? (FILTER_UI.months || [])
    : (family === "hourname" ? (FILTER_UI.hours || []) : []));
  const showEnum = !expr && !none && kind === "one" && enumNames.length;
  const caseful = !expr && !none && family === "string"
    && op !== "is_empty" && op !== "is_not_empty";
  row.dataset.family = family;
  row.querySelector(".filter-json").hidden = !json;
  row.querySelector(".filter-expr").hidden = !expr;
  row.querySelector(".filter-op").hidden = expr;
  const val = row.querySelector(".filter-value");
  const pills = row.querySelector(".filter-pills");
  const enumSel = row.querySelector(".filter-enum");
  val.hidden = expr || none || list || showEnum || periodPicker;
  pills.hidden = expr || none || !list;
  enumSel.hidden = !showEnum;
  if (showEnum) fillEnumSelect(enumSel, enumNames, enumSel.value || val.value);
  const listEl = row.querySelector(".filter-enum-list");
  if (listEl) {
    listEl.innerHTML = "";
    enumNames.forEach((name) => {
      const opt = document.createElement("option");
      opt.value = name;
      listEl.appendChild(opt);
    });
  }
  if (list && !pills.querySelector(".filter-pill") && (val.value || "").trim()) {
    addPillsFromText(row, val.value);
    val.value = "";
  }
  const partMeta = showPart
    ? (FILTER_UI.date_parts || []).find((p) => p.id === partSel.value)
    : null;
  function bindNumberInput(el, placeholder) {
    const commaDec = (FILTER_UI.decimal_sep || "period") === "comma";
    el.type = commaDec ? "text" : "number";
    el.dataset.numeric = "1";
    const extract = !!(partMeta && partMeta.extract);
    const integerCol = (FILTER_UI.integer_types || []).indexOf(type) !== -1;
    const integer = extract || integerCol;
    if (commaDec) {
      el.removeAttribute("step");
    } else {
      el.step = integer ? "1" : "any";
    }
    if (partMeta && partMeta.min != null) el.min = String(partMeta.min);
    else el.removeAttribute("min");
    if (partMeta && partMeta.max != null) el.max = String(partMeta.max);
    else el.removeAttribute("max");
    el.placeholder = placeholder || (partMeta && partMeta.extract === "YEAR" ? "2026" : "Value");
  }
  if (!val.hidden) {
    if (numFam) bindNumberInput(val, partMeta && partMeta.extract === "YEAR" ? "2026" : "Value");
    else if (dateFam) {
      val.type = "date"; val.removeAttribute("min"); val.removeAttribute("max"); val.removeAttribute("step"); val.removeAttribute("data-numeric"); val.placeholder = "";
    } else if (timeFam) {
      val.type = "time"; val.step = "1"; val.removeAttribute("min"); val.removeAttribute("max"); val.removeAttribute("data-numeric"); val.placeholder = "";
    } else {
      val.type = "text"; val.removeAttribute("min"); val.removeAttribute("max"); val.removeAttribute("step"); val.removeAttribute("data-numeric"); val.placeholder = "Value";
    }
  }
  row.querySelector(".filter-value-time").hidden = !ts;
  if (ts) row.querySelector(".filter-value-time").step = picker === "hour" ? "3600" : "1";
  const valTo = row.querySelector(".filter-value-to");
  valTo.hidden = !two || periodPicker;
  ["month", "week", "quarter"].forEach((name) => {
    row.querySelector(".filter-period-" + name).hidden = expr || none || picker !== name;
    row.querySelector(".filter-period-" + name + "-to").hidden = expr || none || !two || picker !== name;
  });
  if (two) {
    if (numFam) bindNumberInput(valTo, "And");
    else if (dateFam) { valTo.type = "date"; valTo.placeholder = ""; }
    else if (timeFam) { valTo.type = "time"; valTo.step = "1"; valTo.placeholder = ""; }
    else { valTo.type = "text"; valTo.removeAttribute("data-numeric"); valTo.placeholder = "And"; }
  }
  row.querySelector(".filter-value-to-time").hidden = !(ts && two);
  row.querySelector(".filter-case").hidden = !caseful;
}
function readFilterLine(row) {
  const col = row.querySelector(".filter-column").value;
  const exprOn = col === CUSTOM_FILTER;
  const opt = row.querySelector(".filter-column").selectedOptions[0];
  const caseWrap = row.querySelector(".filter-case");
  const caseBox = row.querySelector(".filter-case-sensitive");
  const numeric = row.dataset.family === "numeric";
  function maybeCanon(raw) {
    return numeric ? canonNumber(raw) : raw;
  }
  const list = filterOpKind(row.querySelector(".filter-op").value || "is") === "list";
  const pills = list ? pillValues(row).map(maybeCanon) : [];
  const one = !row.querySelector(".filter-enum").hidden
    ? (row.querySelector(".filter-enum").value || "")
    : (periodValueIso(row, false) || maybeCanon(row.querySelector(".filter-value").value || ""));
  return {
    column: exprOn ? "" : col,
    json_key: exprOn || row.querySelector(".filter-json").hidden
      ? ""
      : (row.querySelector(".filter-json").value || "").trim(),
    op: row.querySelector(".filter-op").value || "is",
    date_part: row.querySelector(".filter-part").hidden
      ? ""
      : (row.querySelector(".filter-part").value || ""),
    value: list ? pills.join("\n") : one,
    values: pills,
    value_to: periodValueIso(row, true) || maybeCanon(row.querySelector(".filter-value-to").value || ""),
    value_time: row.querySelector(".filter-value-time").value || "",
    value_to_time: row.querySelector(".filter-value-to-time").value || "",
    expr: exprOn ? (row.querySelector(".filter-expr").value || "").trim() : "",
    type: (opt && opt.dataset.type) || "",
    case_sensitive: !!(caseWrap && !caseWrap.hidden && caseBox && caseBox.checked),
  };
}
function addFilterLine(host, init) {
  const data = init || {};
  const row = document.createElement("div");
  row.className = "filter-line";
  row.innerHTML = (
    '<select class="filter-column" aria-label="' + t("filter_column") + '"></select>'
    + '<input class="filter-json" placeholder="JSON key" autocomplete="off" aria-label="JSON key">'
    + '<select class="filter-part" aria-label="Date part" hidden></select>'
    + '<select class="filter-op" aria-label="' + t("filter_op") + '"></select>'
    + '<select class="filter-enum" aria-label="Filter value" hidden></select>'
    + '<input class="filter-value" placeholder="Value" autocomplete="off" aria-label="Filter value">'
    + '<div class="filter-pills" hidden><input class="filter-pills-input" placeholder="Add a value" autocomplete="off" aria-label="Add filter value"></div>'
    + '<datalist class="filter-enum-list"></datalist>'
    + '<div class="filter-period filter-period-month" hidden><input class="filter-month" type="month" aria-label="Month"></div>'
    + '<div class="filter-period filter-period-week" hidden>'
    + '<input class="filter-week-year" type="number" min="1000" max="9999" placeholder="Year" aria-label="Week year">'
    + '<input class="filter-week-n" type="number" min="1" max="53" placeholder="Week" aria-label="Week number">'
    + "</div>"
    + '<div class="filter-period filter-period-quarter" hidden>'
    + '<input class="filter-quarter-year" type="number" min="1000" max="9999" placeholder="Year" aria-label="Quarter year">'
    + '<select class="filter-quarter-q" aria-label="Quarter"></select>'
    + "</div>"
    + '<input class="filter-value-time" type="time" step="3600" aria-label="Time">'
    + '<input class="filter-value-to" placeholder="And" autocomplete="off" aria-label="Filter value to">'
    + '<div class="filter-period-to filter-period-month-to" hidden><input class="filter-month-to" type="month" aria-label="Month to"></div>'
    + '<div class="filter-period-to filter-period-week-to" hidden>'
    + '<input class="filter-week-year-to" type="number" min="1000" max="9999" placeholder="Year" aria-label="Week year to">'
    + '<input class="filter-week-n-to" type="number" min="1" max="53" placeholder="Week" aria-label="Week number to">'
    + "</div>"
    + '<div class="filter-period-to filter-period-quarter-to" hidden>'
    + '<input class="filter-quarter-year-to" type="number" min="1000" max="9999" placeholder="Year" aria-label="Quarter year to">'
    + '<select class="filter-quarter-q-to" aria-label="Quarter to"></select>'
    + "</div>"
    + '<input class="filter-value-to-time" type="time" step="3600" aria-label="End time">'
    + '<label class="filter-case"><input type="checkbox" class="filter-case-sensitive"> Case sensitive</label>'
    + '<input class="filter-expr" placeholder="SQL boolean" autocomplete="off" aria-label="' + t("filter_sql") + '">'
    + '<button type="button" class="linkish filter-remove">Remove</button>'
  );
  const opSel = row.querySelector(".filter-op");
  fillQuarterSelect(row.querySelector(".filter-quarter-q"));
  fillQuarterSelect(row.querySelector(".filter-quarter-q-to"));
  row.querySelector(".filter-json").value = data.json_key || "";
  row.querySelector(".filter-expr").value = data.expr || "";
  const caseBox = row.querySelector(".filter-case-sensitive");
  if (data.case_sensitive === true || data.case_sensitive === false) {
    caseBox.checked = !!data.case_sensitive;
  } else {
    caseBox.checked = defaultCaseSensitive(data.op || "is");
  }
  const addBtn = host.querySelector(":scope > .add-card-filter");
  if (addBtn) host.insertBefore(row, addBtn);
  else host.appendChild(row);
  filterListSeq += 1;
  const listId = "filter-enum-list-" + filterListSeq;
  row.querySelector(".filter-enum-list").id = listId;
  row.querySelector(".filter-pills-input").setAttribute("list", listId);
  const colSel = row.querySelector(".filter-column");
  const partSel = row.querySelector(".filter-part");
  const enumSel = row.querySelector(".filter-enum");
  const want = data.expr ? CUSTOM_FILTER : (data.column || "");
  function applyValues() {
    const numeric = row.dataset.family === "numeric";
    // A number input drops a value written with a thousands separator.
    const show = (el, v) => (!numeric ? (v || "")
      : (el.type === "number" ? canonNumber(v || "") : displayNumberToken(v || "")));
    const valueEl = row.querySelector(".filter-value");
    const valueToEl = row.querySelector(".filter-value-to");
    valueEl.value = show(valueEl, data.value);
    valueToEl.value = show(valueToEl, data.value_to);
    row.querySelector(".filter-value-time").value = data.value_time || "";
    row.querySelector(".filter-value-to-time").value = data.value_to_time || "";
    if (data.value && enumSel.options.length) {
      enumSel.value = matchDisplayName([...enumSel.options].map((o) => o.value), data.value);
    }
    seedPeriodInputs(row, data.value || "", data.value_to || "");
  }
  syncFilterLine(row);
  if (want) {
    if (want !== CUSTOM_FILTER) ensureOption(colSel, want);
    colSel.value = want;
    syncFilterLine(row);
  }
  if (data.date_part) {
    partSel.value = data.date_part;
    syncFilterLine(row);
  }
  if (data.op) {
    ensureOption(opSel, data.op);
    opSel.value = data.op;
    syncFilterLine(row);
  }
  applyValues();
  addPillsFromText(row, Array.isArray(data.values) && data.values.length
    ? data.values.join("\n")
    : (filterOpKind(data.op || "is") === "list" ? (data.value || "") : ""));
  bindFilterPills(row);
  colSel.addEventListener("change", () => { syncFilterLine(row); filterChanged(); });
  partSel.addEventListener("change", () => { syncFilterLine(row); filterChanged(); });
  enumSel.addEventListener("change", () => { filterChanged(); });
  opSel.addEventListener("change", () => {
    const op = opSel.value;
    if ((FILTER_UI.like_ops || []).indexOf(op) !== -1) caseBox.checked = false;
    else if ((FILTER_UI.exact_string_ops || []).indexOf(op) !== -1) caseBox.checked = true;
    syncFilterLine(row);
    filterChanged();
  });
  ["filter-value", "filter-value-to", "filter-value-time", "filter-value-to-time",
    "filter-json", "filter-expr", "filter-month", "filter-month-to",
    "filter-week-year", "filter-week-n", "filter-week-year-to", "filter-week-n-to",
    "filter-quarter-year", "filter-quarter-q", "filter-quarter-year-to", "filter-quarter-q-to"
    ].forEach((cls) => {
    row.querySelector("." + cls).addEventListener("change", () => {
      syncFilterLine(row);
      filterChanged();
    });
  });
  caseBox.addEventListener("change", () => { filterChanged(); });
  row.querySelector(".filter-remove").addEventListener("click", () => {
    row.remove();
    filterChanged();
    filterRemoved();
  });
  return row;
}
