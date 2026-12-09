{#- Filter chips on a report card: column, operator and value, with operators from FILTER_UI.
    Requires: chipColumns, formChanged, FILTER_UI
    Provides: columnType, filterFamily, fillOps, syncChip, addChip, readChip, .chip
    Used by: funnel.html, retention.html
-#}
// Filter chips on a report card: column, operator, value. The page supplies
// chipColumns() (the table the card reads) and formChanged().
function columnType(name) {
  const col = (chipColumns() || []).find((c) => c && c.name === name);
  return col ? String(col.type || "").toUpperCase().split("(")[0].trim() : "";
}
function filterFamily(type) {
  return (FILTER_UI.type_family || {})[type] || (type ? "other" : "string");
}
function fillOps(sel, family, current) {
  const ids = (FILTER_UI.families || {})[family] || FILTER_UI.families.other || [];
  const numeric = family === "numeric" ? (FILTER_UI.numeric_op_labels || {}) : {};
  sel.innerHTML = "";
  ids.forEach((id) => {
    const opt = document.createElement("option");
    opt.value = id;
    opt.textContent = numeric[id] || (FILTER_UI.ops[id] || {}).label || id;
    sel.appendChild(opt);
  });
  sel.value = ids.includes(current) ? current : ids[0] || "";
}
function syncChip(chip) {
  const colSel = chip.querySelector(".chip-col");
  const opSel = chip.querySelector(".chip-op");
  const family = filterFamily(columnType(colSel.value));
  fillOps(opSel, family, opSel.value);
  const kind = (FILTER_UI.ops[opSel.value] || {}).value || "one";
  chip.querySelector(".chip-value").hidden = kind === "none";
  chip.querySelector(".chip-value-to").hidden = kind !== "two";
  chip.querySelector(".chip-value").placeholder = kind === "list" ? "a, b" : "value";
}
function addChip(host, init) {
  const data = init || {};
  const chip = document.createElement("span");
  chip.className = "chip";
  const colSel = document.createElement("select");
  colSel.className = "chip-col";
  colSel.setAttribute("aria-label", "Filter column");
  const blank = document.createElement("option");
  blank.value = "";
  blank.textContent = "Column";
  colSel.appendChild(blank);
  const names = (chipColumns() || []).map((c) => c && c.name).filter(Boolean);
  if (data.column && !names.includes(data.column)) names.unshift(data.column);
  names.forEach((name) => {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    colSel.appendChild(opt);
  });
  colSel.value = data.column || "";
  const opSel = document.createElement("select");
  opSel.className = "chip-op";
  opSel.setAttribute("aria-label", "Filter operator");
  const opt = document.createElement("option");
  opt.value = data.op || "is";
  opSel.appendChild(opt);
  opSel.value = data.op || "is";
  const value = document.createElement("input");
  value.className = "chip-value";
  value.setAttribute("aria-label", "Filter value");
  value.value = Array.isArray(data.values) && data.values.length ? data.values.join(", ") : (data.value || "");
  const valueTo = document.createElement("input");
  valueTo.className = "chip-value-to";
  valueTo.setAttribute("aria-label", "Filter value, upper bound");
  valueTo.value = data.value_to || "";
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "chip-remove";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "Remove filter");
  remove.addEventListener("click", () => {
    chip.remove();
    formChanged();
  });
  colSel.addEventListener("change", () => syncChip(chip));
  opSel.addEventListener("change", () => syncChip(chip));
  chip.append(colSel, opSel, value, valueTo, remove);
  host.appendChild(chip);
  syncChip(chip);
  return chip;
}
function readChip(chip) {
  const column = chip.querySelector(".chip-col").value;
  return {
    column,
    type: columnType(column),
    op: chip.querySelector(".chip-op").value,
    value: chip.querySelector(".chip-value").value.trim(),
    value_to: chip.querySelector(".chip-value-to").value.trim(),
  };
}
