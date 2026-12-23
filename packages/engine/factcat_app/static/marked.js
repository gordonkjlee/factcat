/** Server copy marks SQL, column labels and commands with backticks (the house
SQL-chrome convention). Every page renders them as code.fc-sql, never as literal
backticks; a sink that can only hold plain text uses unmarked(). */
function appendMarked(el, text) {
  String(text || "").split(/(`[^`]+`)/g).forEach((part) => {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      const code = document.createElement("code");
      code.className = "fc-sql";
      code.textContent = part.slice(1, -1);
      el.appendChild(code);
    } else if (part) {
      el.appendChild(document.createTextNode(part));
    }
  });
}
function unmarked(text) {
  return String(text || "").replace(/`/g, "");
}
