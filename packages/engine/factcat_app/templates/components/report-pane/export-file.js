function downloadBlob(text, filename, type) {
  const blob = new Blob([text.endsWith("\n") ? text : text + "\n"], { type });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}
function exportSlug() {
  const raw = (titleEl.value || "").trim().toLowerCase();
  const slug = raw
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64)
    .replace(/-+$/, "");
  return slug || "factcat-{{ screen }}";
}
function tsvCell(value) {
  return String(value ?? "").replace(/[\t\n\r]+/g, " ");
}
function mdCell(value) {
  return String(value ?? "").replace(/\|/g, "\\|").replace(/[\n\r]+/g, " ");
}
