document.addEventListener("click", (e) => {
  document.querySelectorAll("details.format-pop[open]").forEach((pop) => {
    if (!pop.contains(e.target)) pop.removeAttribute("open");
  });
});
