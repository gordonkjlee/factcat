{#- The wording switch: chrome labels from FILTER_UI in the user's vocabulary (plain or SQL).
    Requires: FILTER_UI
    Provides: sqlPlain, t, tHtml
    Used by: index.html, funnel.html, retention.html
-#}
function sqlPlain(s) {
  return String(s || "").replace(/`/g, "");
}
function t(key) {
  const chrome = FILTER_UI.chrome || {};
  return sqlPlain(chrome[key] || key);
}
function tHtml(key) {
  const mapped = (FILTER_UI.chrome_html || {})[key];
  if (mapped) return mapped;
  return String((FILTER_UI.chrome || {})[key] || key).replace(/`([^`]+)`/g, '<code class="fc-sql">$1</code>');
}
