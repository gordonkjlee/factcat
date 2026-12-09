function flashCopied(btn) {
  btn.classList.add("copied");
  const prev = btn.getAttribute("title") || "";
  btn.setAttribute("title", "Copied");
  setTimeout(() => {
    btn.classList.remove("copied");
    if (prev) btn.setAttribute("title", prev);
  }, 1200);
}
document.getElementById("copy-sql").addEventListener("click", async () => {
  const text = document.getElementById("sql").textContent || "";
  if (!text || document.getElementById("sql").classList.contains("empty")) return;
  await navigator.clipboard.writeText(text);
  flashCopied(document.getElementById("copy-sql"));
});
function exportSqlFile(kind) {
  const el = document.getElementById("sql");
  const text = (el.textContent || "").replace(/\n$/, "");
  if (!text || el.classList.contains("empty")) return;
  const slug = exportSlug();
  if (kind === "md") {
    const title = (titleEl.value || "").trim() || "Factcat {{ screen }} query";
    downloadBlob(
      "## " + title + "\n\n```sql\n" + text + "\n```",
      slug + ".md",
      "text/markdown"
    );
    return;
  }
  downloadBlob(text, slug + ".sql", "application/sql");
}
document.querySelectorAll("[data-sql-export]").forEach((btn) => {
  btn.addEventListener("click", () => {
    exportSqlFile(btn.getAttribute("data-sql-export"));
    btn.closest("details").removeAttribute("open");
  });
});
