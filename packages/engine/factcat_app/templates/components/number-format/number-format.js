{#- Preferences' thousands and decimal separators, read from FILTER_UI, and a number written with them.
    Requires: FILTER_UI
    Provides: thousandChar, decimalChar, applySeps
    Used by: index.html, funnel.html, retention.html
-#}
function thousandChar() {
  const v = FILTER_UI.thousand_sep || "comma";
  if (v === "none") return "";
  if (v === "space") return " ";
  if (v === "period") return ".";
  return ",";
}
function decimalChar() {
  return (FILTER_UI.decimal_sep || "period") === "comma" ? "," : ".";
}
function applySeps(raw) {
  const text = String(raw);
  const m = text.match(/^([+-]?)(\d+)(?:\.(\d+))?(.*)$/);
  if (!m) return text;
  const thou = thousandChar();
  const dec = decimalChar();
  let intp = m[2];
  if (thou) intp = intp.replace(/\B(?=(\d{3})+(?!\d))/g, thou);
  return m[1] + intp + (m[3] != null ? dec + m[3] : "") + (m[4] || "");
}
