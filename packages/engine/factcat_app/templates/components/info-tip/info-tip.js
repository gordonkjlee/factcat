{#- A help (i) beside a control's label, opening a toggletip in flow under the control.
    Requires: appendMarked
    Provides: infoTipButton, infoTipPanel, fillInfoTip, closeInfoTips, .info-tip-btn, .info-tip
    Used by: index.html
-#}
// No hover-open: on hover the tip fought the select under it. Click, Enter or
// Space toggles; Esc closes and gives focus back; one tip is open at a time.
function infoTipButton(tipId, about) {
  return '<button type="button" class="info-tip-btn" aria-expanded="false" aria-controls="'
    + tipId + '" aria-label="About ' + String(about).replace(/[<>&"]/g, "") + '">i</button>';
}
function infoTipPanel(tipId, key) {
  return '<div class="info-tip" id="' + tipId + '" role="note" data-tip="' + key + '" hidden></div>';
}
// A tip is a list of paragraphs and [term, text] bullets, already in the user's wording.
function fillInfoTip(panel, blocks) {
  panel.innerHTML = "";
  let list = null;
  (blocks || []).forEach((block) => {
    if (Array.isArray(block)) {
      if (!list) list = panel.appendChild(document.createElement("ul"));
      const li = list.appendChild(document.createElement("li"));
      const term = li.appendChild(document.createElement("b"));
      appendMarked(term, block[0]);
      li.appendChild(document.createTextNode(": "));
      appendMarked(li, block[1]);
      return;
    }
    list = null;
    appendMarked(panel.appendChild(document.createElement("p")), block);
  });
}
function closeInfoTips(except) {
  document.querySelectorAll('.info-tip-btn[aria-expanded="true"]').forEach((btn) => {
    if (btn === except) return;
    btn.setAttribute("aria-expanded", "false");
    const panel = document.getElementById(btn.getAttribute("aria-controls"));
    if (panel) panel.hidden = true;
  });
}
document.addEventListener("click", (e) => {
  const btn = e.target.closest && e.target.closest(".info-tip-btn");
  if (!btn) return;
  e.preventDefault();
  const panel = document.getElementById(btn.getAttribute("aria-controls"));
  if (!panel) return;
  const open = btn.getAttribute("aria-expanded") !== "true";
  closeInfoTips(btn);
  btn.setAttribute("aria-expanded", open ? "true" : "false");
  if (open) btn.dispatchEvent(new CustomEvent("info-tip-open", {bubbles: true, detail: {panel}}));
  panel.hidden = !open;
});
// Esc belongs to the tip only while focus is in its control block: a menu or
// dialog elsewhere that handles Esc must keep its focus.
function infoTipBlock(btn, panel) {
  let block = btn.parentElement;
  while (block && !block.contains(panel)) block = block.parentElement;
  return block;
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.defaultPrevented) return;
  const btn = document.querySelector('.info-tip-btn[aria-expanded="true"]');
  if (!btn) return;
  const block = infoTipBlock(btn, document.getElementById(btn.getAttribute("aria-controls")));
  if (!block || !block.contains(document.activeElement)) return;
  closeInfoTips();
  btn.focus();
});
