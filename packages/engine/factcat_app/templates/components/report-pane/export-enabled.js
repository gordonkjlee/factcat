function setExportEnabled(copyId, popId, on) {
  document.getElementById(copyId).disabled = !on;
  const pop = document.getElementById(popId);
  pop.classList.toggle("disabled", !on);
  if (!on) pop.removeAttribute("open");
}
