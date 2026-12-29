{#- A long list you can type into: the text narrows it to the names that contain it, in any case, with
    the match in bold. It sits over a real select that stays in the page, hidden, so the select's name,
    value, change events and the saved form are unchanged; typed text is never a value. WAI-ARIA
    combobox with a listbox, opened in flow under the field.
    Requires: none
    Provides: fcCombobox, fcComboboxes, .fc-combo
    Used by: index.html, funnel.html, retention.html, setup.html, preferences.html
-#}
let fcComboSeq = 0;
const FC_SELECT_VALUE = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
const FC_SELECT_INDEX = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
// A row that is a mode, not a name ((none), (any event), SQL expression…) always shows, first.
function fcComboSpecial(opt) {
  return opt.value === "" || opt.value.startsWith("__");
}
// An empty row worded as a prompt ("Pick an event") is no choice: it goes once the person types.
function fcComboPrompt(opt) {
  return opt.value === "" && !opt.textContent.trim().startsWith("(");
}
// words: {one: "event", many: "events"}, what the list holds, for its count line.
function fcCombobox(select, words) {
  if (select.fcCombo) return select.fcCombo;
  const id = "fc-combo-" + (++fcComboSeq);
  const box = document.createElement("div");
  box.className = "fc-combo";
  box.innerHTML = '<div class="fc-combo-field"><input type="text" class="fc-combo-input" role="combobox"'
    + ' aria-autocomplete="list" aria-expanded="false" autocomplete="off" spellcheck="false">'
    + '<svg class="fc-combo-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"'
    + ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></div>'
    + '<div class="fc-combo-pop" hidden><ul role="listbox"></ul></div><p class="fc-combo-count" role="status"></p>';
  const input = box.querySelector("input");
  const pop = box.querySelector(".fc-combo-pop");
  const list = box.querySelector("ul");
  const count = box.querySelector(".fc-combo-count");
  input.id = id + "-input";
  list.id = id + "-list";
  input.setAttribute("aria-controls", list.id);
  const label = select.id ? document.querySelector('label[for="' + CSS.escape(select.id) + '"]') : null;
  if (label) {
    if (!label.id) label.id = id + "-label";
    input.setAttribute("aria-labelledby", label.id);
    list.setAttribute("aria-labelledby", label.id);
    // The label points at the hidden select; a click on its words lands in the field.
    label.addEventListener("click", (e) => {
      if (e.target.closest("button, a, input, select")) return;
      e.preventDefault();
      input.focus();
    });
  } else {
    const name = select.getAttribute("aria-label") || "";
    input.setAttribute("aria-label", name);
    list.setAttribute("aria-label", name);
  }
  const wasFocused = document.activeElement === select;
  select.after(box);
  select.classList.add("fc-combo-native");
  select.tabIndex = -1;

  let open = false;
  let typed = false;
  let active = -1;
  // The value Enter was last shown to pick; null until typing or an arrow chooses one.
  let held = null;
  let rows = [];
  let groupSeq = 0;
  const shown = () => {
    const opt = select.options[FC_SELECT_INDEX.get.call(select)];
    return opt ? opt.textContent : "";
  };
  function sync() {
    box.hidden = select.hidden;
    input.disabled = select.disabled;
    if (!typed) input.value = shown();
    if (open && (select.hidden || select.disabled)) closeList();
    else if (open) render();
  }
  // Pages set the value from script, which fires nothing: the field follows every way in.
  Object.defineProperty(select, "value", {
    configurable: true,
    get() { return FC_SELECT_VALUE.get.call(this); },
    set(v) { FC_SELECT_VALUE.set.call(this, v); sync(); },
  });
  Object.defineProperty(select, "selectedIndex", {
    configurable: true,
    get() { return FC_SELECT_INDEX.get.call(this); },
    set(v) { FC_SELECT_INDEX.set.call(this, v); sync(); },
  });
  select.focus = (opts) => input.focus(opts);
  new MutationObserver(sync).observe(select, {
    childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["hidden", "disabled"],
  });

  function optionRow(opt, query) {
    const li = document.createElement("li");
    li.id = id + "-o" + opt.index;
    li.setAttribute("role", "option");
    li.dataset.index = String(opt.index);
    li.setAttribute("aria-selected", String(opt.index === FC_SELECT_INDEX.get.call(select)));
    if (opt.disabled) li.setAttribute("aria-disabled", "true");
    const text = opt.textContent;
    const at = query ? text.toLowerCase().indexOf(query) : -1;
    if (at < 0) {
      li.textContent = text;
    } else {
      const strong = document.createElement("strong");
      strong.textContent = text.slice(at, at + query.length);
      li.append(text.slice(0, at), strong, text.slice(at + query.length));
    }
    return li;
  }
  function render() {
    const raw = typed ? input.value.trim() : "";
    const query = raw.toLowerCase();
    const hit = (opt) => !query || opt.textContent.toLowerCase().includes(query);
    list.innerHTML = "";
    const parts = [];
    for (const child of select.children) {
      if (child.tagName !== "OPTION" || !fcComboSpecial(child)) parts.push(child);
      else if (!(query && fcComboPrompt(child))) list.appendChild(optionRow(child, ""));
    }
    let total = 0;
    let matched = 0;
    for (const part of parts) {
      if (part.tagName === "OPTION") {
        total += 1;
        if (hit(part)) {
          matched += 1;
          list.appendChild(optionRow(part, query));
        }
        continue;
      }
      const opts = [...part.children].filter((o) => o.tagName === "OPTION");
      total += opts.length;
      const kept = opts.filter(hit);
      if (!kept.length) continue;
      matched += kept.length;
      const group = document.createElement("li");
      group.setAttribute("role", "group");
      const head = document.createElement("div");
      head.className = "fc-combo-group";
      head.id = id + "-g" + (++groupSeq);
      head.setAttribute("role", "presentation");
      head.textContent = part.label;
      group.setAttribute("aria-labelledby", head.id);
      const members = document.createElement("ul");
      members.setAttribute("role", "none");
      kept.forEach((opt) => members.appendChild(optionRow(opt, query)));
      group.append(head, members);
      list.appendChild(group);
    }
    rows = [...list.querySelectorAll('[role="option"]')];
    const one = (words && words.one) || "item";
    const many = (words && words.many) || "items";
    if (query && !matched) count.textContent = "No " + one + " contains \u201c" + raw + "\u201d.";
    else if (query) count.textContent = matched + " of " + total + " " + (total === 1 ? one : many);
    else count.textContent = total + " " + (total === 1 ? one : many);
    // Names can arrive while the list is open: Enter keeps the name it was on, or picks nothing if it has gone.
    if (held !== null) setActive(rows.findIndex((li) => optionOf(li).value === held));
    // Typing puts the first matching name under Enter; opening puts the current value there.
    else if (query) choose(rows.findIndex((li) => !fcComboSpecial(optionOf(li))));
    else setActive(rows.findIndex((li) => li.getAttribute("aria-selected") === "true"));
  }
  const optionOf = (li) => select.options[Number(li.dataset.index)];
  function choose(i) {
    setActive(i);
    if (active >= 0) held = optionOf(rows[active]).value;
  }
  function setActive(i) {
    rows.forEach((li) => li.classList.remove("active"));
    active = i >= 0 && i < rows.length ? i : -1;
    if (active < 0) {
      input.removeAttribute("aria-activedescendant");
      return;
    }
    rows[active].classList.add("active");
    input.setAttribute("aria-activedescendant", rows[active].id);
    rows[active].scrollIntoView({ block: "nearest" });
  }
  function openList() {
    if (open || select.hidden || select.disabled) return;
    open = true;
    held = null;
    pop.hidden = false;
    box.classList.add("open");
    input.setAttribute("aria-expanded", "true");
    render();
  }
  function closeList() {
    open = false;
    count.textContent = "";
    pop.hidden = true;
    box.classList.remove("open");
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  // Leaving without a pick puts the field back to the value it holds.
  function restore() {
    typed = false;
    input.value = shown();
  }
  function pick(index) {
    const opt = select.options[index];
    if (!opt || opt.disabled) return;
    const changed = FC_SELECT_INDEX.get.call(select) !== index;
    FC_SELECT_INDEX.set.call(select, index);
    closeList();
    restore();
    if (changed) {
      select.dispatchEvent(new Event("input", { bubbles: true }));
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
  input.addEventListener("click", () => {
    if (typed) return;
    if (open) closeList();
    else openList();
  });
  // A press in a field that already has focus would drop the caret after the shown name, so typing
  // would append to it; keep the whole name selected instead, as a fresh focus does.
  input.addEventListener("mousedown", (e) => {
    if (typed || document.activeElement !== input) return;
    e.preventDefault();
    input.select();
  });
  input.addEventListener("focus", () => input.select());
  // Typing is a search, not an edit: the page hears only the select, so a search never autosaves.
  ["input", "change"].forEach((type) => input.addEventListener(type, (e) => e.stopPropagation()));
  // The first edit of a shown name, of any kind, replaces it: a pick leaves the caret after the name, so
  // a paste or Backspace would edit inside it.
  input.addEventListener("beforeinput", () => {
    if (!typed) input.select();
  });
  input.addEventListener("input", () => {
    typed = true;
    held = null;
    if (open) render();
    else openList();
  });
  input.addEventListener("keydown", (e) => {
    // The key belongs to the input method; Safari sends the one that ends a composition after it, as code 229.
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        openList();
        return;
      }
      if (e.altKey) {
        if (e.key === "ArrowUp") closeList();
        return;
      }
      const step = e.key === "ArrowDown" ? 1 : -1;
      const from = active < 0 ? (step > 0 ? -1 : rows.length) : active;
      choose(Math.min(rows.length - 1, Math.max(0, from + step)));
    } else if (e.key === "Enter") {
      // Never the form's: Enter in a text field would submit it and run the query.
      e.preventDefault();
      if (open && active >= 0) pick(Number(rows[active].dataset.index));
    } else if (e.key === "Escape") {
      if (!open && !typed) return;
      e.preventDefault();
      e.stopPropagation();
      closeList();
      restore();
    } else if (e.key === "Tab") {
      closeList();
      restore();
    }
  });
  input.addEventListener("blur", () => {
    closeList();
    restore();
  });
  // A press on the list must not take focus from the field, or the blur closes it under the click.
  list.addEventListener("mousedown", (e) => e.preventDefault());
  list.addEventListener("click", (e) => {
    const li = e.target.closest('[role="option"]');
    if (li) pick(Number(li.dataset.index));
  });
  sync();
  if (wasFocused) input.focus();
  select.fcCombo = { input, box, open: openList, close: closeList };
  return select.fcCombo;
}
// Every select under root that matches one of [selector, words], now and as cards are added.
function fcComboboxes(root, specs) {
  const enhance = (node) => specs.forEach(([selector, words]) => {
    if (node.matches(selector)) fcCombobox(node, words);
    node.querySelectorAll(selector).forEach((sel) => fcCombobox(sel, words));
  });
  enhance(root);
  new MutationObserver((changes) => changes.forEach((m) => m.addedNodes.forEach((n) => {
    if (n.nodeType === 1) enhance(n);
  }))).observe(root, { childList: true, subtree: true });
}
