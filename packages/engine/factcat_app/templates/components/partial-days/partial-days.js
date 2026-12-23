{#- The days a cut-short period covers, written short ("1 Nov", "1–6 Dec", "29 Sep–2 Oct").
    Requires: none
    Context: none
    Provides: shortDay, daysText
    Used by: index.html
-#}
function shortDay(iso, withYear) {
  const opts = { day: "numeric", month: "short", timeZone: "UTC" };
  if (withYear) opts.year = "numeric";
  return new Date(iso + "T00:00:00Z").toLocaleDateString("en-GB", opts);
}
// The server sends [first, last]; the year shows only when the span crosses one.
function daysText(span) {
  const [a, b] = span;
  if (a === b) return shortDay(a);
  const years = a.slice(0, 4) !== b.slice(0, 4);
  if (!years && a.slice(0, 7) === b.slice(0, 7)) return String(Number(a.slice(8, 10))) + "\u2013" + shortDay(b);
  return shortDay(a, years) + "\u2013" + shortDay(b, years);
}
