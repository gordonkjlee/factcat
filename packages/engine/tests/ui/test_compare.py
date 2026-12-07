"""Compare on the Events chart, in a real browser. The warehouse is never asked.

/api/run is answered by hand; the Compare menu is the app's own (it reads no
warehouse). What is asserted is the page: the fainter mark under each series,
the legend key, the tooltip, the three table and export columns, the stale
note, and that the two reserved row keys are skipped only on a run that
carries a comparison.

Mutations that must fail:

- skip the two keys on every run (``compareKeys`` always set):
  ``test_a_plain_run_after_a_compared_one_keeps_a_column_named_like_its_keys``;
- compute a percentage for a partial period or a zero base (``changeOf``):
  ``test_a_line_chart_draws_the_earlier_period_fainter_and_under``;
- divide by the base as it is, not by its size (``changeOf``):
  ``test_a_change_from_a_negative_base_keeps_its_direction``;
- drop the earlier bars' ``order``: ``test_bars_put_the_earlier_bar_beside_its_own``;
- post a leftover offset instead of the menu's (``applyCompareChoice``), or
  run without waiting for the menu:
  ``test_a_year_earlier_posts_the_offset_the_menu_names``;
- spell the chosen option in full when the list is closed, never spell it in
  full when it opens, or let the control size to its text (``syncCompareText``):
  ``test_the_closed_control_reads_the_name_and_the_list_carries_the_dates``;
- skip the return to the name on Escape's release, or when the opening event
  comes again: ``test_however_the_list_closes_the_control_reads_the_name``;
- leave a refused choice enabled (``paintCompareOptions``):
  ``test_a_choice_the_server_refuses_is_disabled_with_its_sentence``.
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from factcat_app.query import COMPARE_CUT_NOTE, COMPARE_RANGE_REASON

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

NBSP = " "
# The page's own number formatting writes a negative with this sign.
MINUS = "-"
BEFORE = [(date.fromisoformat(d) - timedelta(days=8)).isoformat() for d in DAYS]
SENTENCE = "Compared with the 8 days before."
OPTIONS = [
    {"value": "", "name": "No comparison", "label": "No comparison", "compare": ""},
    {"value": "previous", "name": "Previous period", "label": "Previous period: then",
     "compare": "previous"},
    {"value": "year", "name": "A year earlier", "label": "A year earlier: long ago",
     "compare": "offset", "compare_n": 52, "compare_unit": "week"},
]
COMPARED = {**MAPPING, "compare": "previous", "chart_type": "line", "pane_volume_open": False}
NOW = [40, 42, 41, 0, 39, 44, 40, 12]
THEN = [50, 0, 41, 10, None, 40, 80, 30]


def _compare(**extra) -> dict:
    meta = {"mode": "previous", "sentence": SENTENCE, "first": BEFORE[0], "last": BEFORE[-1],
            "shown": True, "truncated": False, "options": OPTIONS}
    meta.update(extra)
    return meta


def _answer(rows, **extra) -> dict:
    body = {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False,
            "limit": 1000, "compare": _compare()}
    body.update(extra)
    return body


def _rows(**labels) -> list[dict]:
    return [
        {"bucket": d, **labels, "value": v, "incomplete": i == 7, "fc_prev": p, "fc_prev_bucket": b}
        for i, (d, v, p, b) in enumerate(zip(DAYS, NOW, THEN, BEFORE))
    ]


def _table(page) -> list[list[str]]:
    return page.evaluate("""() => [...document.querySelectorAll("#result-table tr")].map(
      (tr) => [...tr.children].filter((c) => !c.hidden).map((c) => c.textContent.trim()))""")


def _tooltip(page, dataset: int, index: int) -> dict:
    return page.evaluate("""([d, i]) => {
      const el = chart.getDatasetMeta(d).data[i];
      chart.tooltip.setActiveElements([{datasetIndex: d, index: i}], {x: el.x, y: el.y});
      chart.update();
      return {title: chart.tooltip.title, lines: chart.tooltip.body.flatMap((b) => b.lines)};
    }""", [dataset, index])


def _exports(page) -> dict:
    return page.evaluate("""() => {
      const got = {};
      downloadBlob = (text, name) => { got[name.split(".").pop()] = text; };
      ["csv", "tsv", "json", "md"].forEach(exportTable);
      return got;
    }""")


def test_a_line_chart_draws_the_earlier_period_fainter_and_under(new_page, base_url):
    ev = _open(new_page, base_url, COMPARED, run=_answer(_rows()))
    assert ev.page.input_value("#compare_choice") == "previous"
    ev.run_query()
    assert ev.errors == []
    assert ev.run_calls[0]["compare"] == "previous"
    sets = ev.page.evaluate("""() => chart.data.datasets.map((d, i) => ({
      type: chart.config.type, data: d.data, color: d.borderColor, of: d.fcEarlierOf ?? null,
      dashed: chart.getDatasetMeta(i).dataset.segments !== undefined
        && d.data.map((_, k) => k).some((k) => d.segment && d.segment.borderDash({p1DataIndex: k})),
    }))""")
    now, then = sets
    assert (now["type"], now["data"], now["of"]) == ("line", NOW, None)
    assert (then["data"], then["of"]) == (THEN, 0)
    # The series' own colour, fainter; dashes stay the current line's partial period.
    assert (now["color"], then["color"]) == ("#C4841D", "rgba(196, 132, 29, 0.55)")
    assert (now["dashed"], then["dashed"]) == (True, False)
    # Listed after the current line and on the same order: drawn first, so under it.
    assert ev.page.evaluate("() => chart.data.datasets.map((d) => d.order)") == [0, 0]
    legend = ev.page.evaluate("() => chart.legend.legendItems.map((i) => i.text)")
    # One series has no legend of its own; with a comparison there are two marks to name.
    assert legend == [ev.page.input_value("#chart-title"), "fainter line: previous period"]
    assert ev.page.inner_text("#compare-note") == SENTENCE

    tip = _tooltip(ev.page, 0, 0)
    assert tip["title"] == [f"{DAYS[0]} · compared with {BEFORE[0]}"]
    assert tip["lines"] == [f"40 · before 50 · {MINUS}20{NBSP}%"]
    # The earlier point alone says the same thing as the pair it belongs to.
    assert _tooltip(ev.page, 1, 0) == tip
    assert _tooltip(ev.page, 0, 1)["lines"] == ["42 · before 0 · no base"]
    assert _tooltip(ev.page, 0, 4)["lines"] == ["39 · no base"]
    assert _tooltip(ev.page, 0, 7)["lines"] == ["12 · before 30 · partial day, through today"]

    head, *body = _table(ev.page)
    assert head[-3:] == ["Compared day", "Before", "Change"]
    assert [r[-3:] for r in body] == [
        [BEFORE[0], "50", f"{MINUS}20{NBSP}%"],
        [BEFORE[1], "0", "no base"],
        [BEFORE[2], "41", f"0{NBSP}%"],
        [BEFORE[3], "10", f"{MINUS}100{NBSP}%"],
        [BEFORE[4], "", "no base"],
        [BEFORE[5], "40", f"+10{NBSP}%"],
        [BEFORE[6], "80", f"{MINUS}50{NBSP}%"],
        [BEFORE[7], "30", "partial day"],
    ]

    out = _exports(ev.page)
    csv = [line.split(",") for line in out["csv"].splitlines()]
    assert csv[0][-4:] == ["Compared day", "Before", "Change", "incomplete"]
    assert csv[1][-4:] == [BEFORE[0], "50", "-0.2", "false"]
    # Raw exports keep Change numeric: the words stay on the table, the copy and Markdown.
    assert csv[2][-4:] == [BEFORE[1], "0", "", "false"]
    assert csv[8][-4:] == [BEFORE[7], "30", "", "true"]
    assert out["tsv"].splitlines()[8].split("	")[-4:] == csv[8][-4:]
    assert out["tsv"].splitlines()[1].split("\t")[-4:] == csv[1][-4:]
    first = json.loads(out["json"])[0]
    assert list(first)[-4:] == ["fc_prev_bucket", "fc_prev", "fc_change", "incomplete"]
    assert (first["fc_prev_bucket"], first["fc_prev"], first["fc_change"]) == (BEFORE[0], 50, -0.2)
    assert [r["fc_change"] for r in json.loads(out["json"])] == [-0.2, None, 0, -1, None, 0.1, -0.5, None]
    md = out["md"].splitlines()
    assert md[0].endswith("| Compared day | Before | Change |")
    assert md[2].endswith(f"| {BEFORE[0]} | 50 | {MINUS}20{NBSP}% |")
    assert md[3].endswith(f"| {BEFORE[1]} | 0 | no base |") and md[9].endswith("| 30 | partial day |")
    copied = ev.page.evaluate("""async () => {
      let text = "";
      navigator.clipboard.writeText = async (t) => { text = t; };
      document.getElementById("copy-table").click();
      await new Promise((r) => setTimeout(r, 50));
      return text.split("\\n").slice(0, 2).map((l) => l.split("\\t").slice(-3));
    }""")
    assert copied == [["Compared day", "Before", "Change"], [BEFORE[0], "50", f"{MINUS}20{NBSP}%"]]


def test_a_change_from_a_negative_base_keeps_its_direction(new_page, base_url):
    pairs = [(-50, -100), (-100, -50), (50, -100), (-150, -100)]
    rows = [{"bucket": d, "value": now, "incomplete": False, "fc_prev": then, "fc_prev_bucket": b}
            for d, b, (now, then) in zip(DAYS, BEFORE, pairs)]
    ev = _open(new_page, base_url, COMPARED, run=_answer(rows))
    ev.run_query()
    assert ev.errors == []
    # A sum that rose from -100 to -50 rose by half of the base's size.
    assert [r[-1] for r in _table(ev.page)[1:]] == [
        f"+50{NBSP}%", f"{MINUS}100{NBSP}%", f"+150{NBSP}%", f"{MINUS}50{NBSP}%"]
    assert [r["fc_change"] for r in json.loads(_exports(ev.page)["json"])] == [0.5, -1, 1.5, -0.5]
    assert _tooltip(ev.page, 0, 0)["lines"] == [f"-50 · before -100 · +50{NBSP}%"]


def test_a_line_with_no_earlier_values_gets_no_fainter_mark_and_says_so(new_page, base_url):
    rows = _rows(plan="pro") + [
        {"bucket": d, "plan": "enterprise", "value": 5, "incomplete": i == 7, "fc_prev": None,
         "fc_prev_bucket": b}
        for i, (d, b) in enumerate(zip(DAYS, BEFORE))
    ]
    ev = _open(new_page, base_url, COMPARED, run=_answer(rows))
    ev.run_query()
    assert ev.errors == []
    got = ev.page.evaluate("""() => ({
      of: chart.data.datasets.map((d) => d.fcEarlierOf ?? null),
      legend: chart.legend.legendItems.map((i) => i.text),
    })""")
    assert got["of"] == [None, None, 0]
    assert got["legend"] == ["pro", "enterprise (no rows before)", "fainter line: previous period"]
    assert _tooltip(ev.page, 0, 0)["lines"] == [f"pro: 40 · before 50 · {MINUS}20{NBSP}%"]
    # Hiding a series takes its earlier mark with it; the naming key is not a switch.
    shown = ev.page.evaluate("""() => {
      const click = (i) => chart.options.plugins.legend.onClick({}, chart.legend.legendItems[i], chart.legend);
      click(2);
      const after_key = chart.data.datasets.map((_, k) => chart.isDatasetVisible(k));
      click(0);
      return [after_key, chart.data.datasets.map((_, k) => chart.isDatasetVisible(k))];
    }""")
    assert shown == [[True, True, True], [False, True, False]]


def test_bars_put_the_earlier_bar_beside_its_own(new_page, base_url):
    ev = _open(new_page, base_url, {**COMPARED, "chart_type": "bar"}, run=_answer(_rows()))
    ev.run_query()
    assert ev.errors == []
    got = ev.page.evaluate("""() => ({
      type: chart.config.type,
      now: chart.getDatasetMeta(0).data.map((b) => [b.x, b.width]),
      then: chart.getDatasetMeta(1).data.map((b) => [b.x, b.width]),
      fill: chart.data.datasets[1].backgroundColor,
      legend: chart.legend.legendItems.map((i) => i.text).pop(),
    })""")
    assert got["type"] == "bar"
    assert (got["fill"], got["legend"]) == ("rgba(196, 132, 29, 0.55)", "fainter bar: previous period")
    for (x_now, w_now), (x_then, w_then) in zip(got["now"], got["then"]):
        # Side by side, the earlier one on the left, not overlapping.
        assert x_then + w_then / 2 <= x_now - w_now / 2 + 0.5, (x_then, x_now)


def test_a_cyclic_chart_pairs_slot_with_slot(new_page, base_url):
    mapping = {**COMPARED, "chart_type": "auto", "grain": "day_of_week", "range_unit": "week",
               "range_n": 8, "include_current": False}
    rows = [{"bucket": str(i), "value": 10 * (i + 1), "incomplete": False, "fc_prev": 20,
             "fc_prev_bucket": str(i)} for i in range(7)]
    ev = _open(new_page, base_url, mapping, run=_answer(rows))
    ev.run_query()
    assert ev.errors == []
    got = ev.page.evaluate("""() => ({
      type: chart.config.type, labels: chart.data.labels,
      then: chart.data.datasets[1].data, bars: chart.getDatasetMeta(1).data.length,
    })""")
    assert (got["type"], got["then"], got["bars"]) == ("bar", [20] * 7, 7)
    # A slot sits over itself, so the title does not repeat it.
    tip = _tooltip(ev.page, 0, 0)
    assert tip == {"title": [got["labels"][0]], "lines": [f"10 · before 20 · {MINUS}50{NBSP}%"]}
    head, *body = _table(ev.page)
    assert head[-3:] == ["Compared day of week", "Before", "Change"]
    assert [r[0] for r in body] == [r[-3] for r in body] == got["labels"]
    assert body[3][-1] == f"+100{NBSP}%"


def test_changing_compare_marks_the_chart_stale_and_asks_for_a_new_estimate(new_page, base_url):
    ev = _open(new_page, base_url, COMPARED, run=_answer(_rows()))
    estimates: list[dict] = []

    def estimate(route):
        estimates.append(json.loads(route.request.post_data or "{}"))
        route.fulfill(status=200, content_type="application/json", body=json.dumps(
            {"ok": True, "bytes": 3 * 1024 ** 3, "cap": 10 * 1024 ** 3, "over_cap": False}))

    ev.page.route("**/api/estimate", estimate)
    ev.run_query()
    assert ev.page.is_hidden("#chart-stale") and ev.page.is_hidden("#table-stale")
    ev.page.select_option("#compare_choice", "")
    stale = "Showing the last run. Run again to apply form changes."
    assert ev.page.inner_text("#chart-stale") == ev.page.inner_text("#table-stale") == stale
    ev.page.wait_for_timeout(900)
    assert estimates and estimates[-1]["compare"] == ""
    assert "Both periods" not in ev.page.get_attribute("#run-estimate", "title")
    # Back on the choice it was drawn with, the chart is current again.
    ev.page.select_option("#compare_choice", "previous")
    assert ev.page.is_hidden("#chart-stale")
    ev.page.wait_for_timeout(900)
    assert estimates[-1]["compare"] == "previous"
    assert ev.page.get_attribute("#run-estimate", "title").endswith("Both periods are in this one query.")
    assert ev.errors == []


def test_a_plain_run_after_a_compared_one_keeps_a_column_named_like_its_keys(new_page, base_url):
    ev = _open(new_page, base_url, COMPARED, run=_answer(_rows()))
    ev.run_query()
    assert _table(ev.page)[0][-1] == "Change"
    ev.page.select_option("#compare_choice", "")
    # Without a comparison a column called fc_prev is the caller's own group.
    ev.run = {
        "ok": True, "sql": "SELECT 1", "series_order": [], "truncated": False, "limit": 1000,
        "rows": [{"bucket": d, "fc_prev": g, "value": v, "incomplete": False}
                 for d in DAYS[:3] for g, v in (("cart", 2), ("home", 1))],
    }
    ev.run_query()
    assert ev.errors == []
    assert ev.run_calls[-1]["compare"] == ""
    got = ev.page.evaluate("""() => ({
      lines: chart.data.datasets.map((d) => [d.label, d.fcEarlierOf ?? null, d.data]),
      legend: chart.legend.legendItems.map((i) => i.text),
    })""")
    assert got["lines"] == [["cart", None, [2, 2, 2]], ["home", None, [1, 1, 1]]]
    assert got["legend"] == ["cart", "home"]
    head, *body = _table(ev.page)
    assert len(head) == 3 and head[1] == "fc_prev"
    assert body[0][1:] == ["cart", "2"] and body[1][1:] == ["home", "1"]
    assert ev.page.is_hidden("#compare-note")
    assert _tooltip(ev.page, 0, 0) == {"title": [DAYS[0]], "lines": ["cart: 2"]}
    assert "fc_change" not in _exports(ev.page)["json"]


def test_a_comparison_the_row_limit_cut_is_not_drawn_and_says_so(new_page, base_url):
    rows = [{"bucket": d, "value": v, "incomplete": False} for d, v in zip(DAYS, NOW)]
    cut = _compare(shown=False, truncated=True, note=COMPARE_CUT_NOTE)
    ev = _open(new_page, base_url, COMPARED, run=_answer(rows, compare=cut))
    ev.run_query()
    assert ev.errors == []
    assert ev.page.evaluate("() => chart.data.datasets.length") == 1
    assert ev.page.inner_text("#compare-note") == f"{COMPARE_CUT_NOTE} Load more (2,000)"
    assert len(_table(ev.page)[0]) == 2
    ev.page.click("#compare-note button")
    ev.page.wait_for_timeout(400)
    assert ev.run_calls[-1]["query_row_limit_run"] == "2000"


def test_a_year_earlier_posts_the_offset_the_menu_names(new_page, base_url):
    ev = _open(new_page, base_url, {**COMPARED, "compare": ""}, run=_answer(_rows()))
    labels = ev.page.evaluate("() => [...document.getElementById('compare_choice').options].map((o) => o.textContent)")
    assert labels[0] == "No comparison"
    # Each choice carries the dates it would compare with.
    assert labels[1].startswith("Previous period: ") and labels[2].startswith("A year earlier: ")
    width = "() => document.getElementById('compare_choice').getBoundingClientRect().width"
    closed = ev.page.evaluate(width)
    ev.page.select_option("#compare_choice", "year")
    # The dates in the chosen option do not resize the control or move its neighbours.
    assert ev.page.evaluate(width) == closed
    ev.page.dispatch_event("#compare_choice", "pointerdown")
    assert ev.page.evaluate(width) == closed
    ev.run_query()
    sent = ev.run_calls[-1]
    assert (sent["compare"], sent["compare_n"], sent["compare_unit"]) == ("offset", "52", "week")
    assert ev.page.evaluate("() => chart.legend.legendItems.map((i) => i.text).pop()") == (
        "fainter line: previous period")
    # A range counted in months moves back by months: the menu says which, and Run waits for it.
    held = []
    ev.page.route("**/api/compare_options", lambda route: held.append(route))
    ev.page.select_option("#grain", "month")
    ev.page.click("#run")
    ev.page.wait_for_timeout(400)
    assert len(ev.run_calls) == 1 and held
    for route in held:
        route.continue_()
    ev.page.wait_for_function("document.getElementById('compare_n').value === '12'")
    ev.page.wait_for_timeout(400)
    assert len(ev.run_calls) == 2
    sent = ev.run_calls[-1]
    assert (sent["grain"], sent["compare"], sent["compare_n"], sent["compare_unit"]) == (
        "month", "offset", "12", "month")
    assert ev.errors == []


def test_a_choice_the_server_refuses_is_disabled_with_its_sentence(new_page, base_url):
    refused = [OPTIONS[0], OPTIONS[1],
               {**OPTIONS[2], "label": "A year earlier", "disabled": True, "reason": COMPARE_RANGE_REASON}]
    answers = [(200, {"ok": True, "options": refused}),
               (400, {"ok": False, "error": "Start date must be on or before end date."})]

    def menu(route):
        status, body = answers[0]
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    page = new_page(viewport={"width": 1440, "height": 1000})
    page.route("**/api/compare_options", menu)
    ev = _open(lambda **_: page, base_url, {**COMPARED, "compare": "offset"})
    read = """() => [document.getElementById("compare_choice").title,
      ...[...document.getElementById("compare_choice").options].map(
        (o) => [o.value, o.disabled, o.title, o.textContent])]"""
    assert ev.page.evaluate(read) == [
        # The saved choice stays chosen, and the closed control carries its reason.
        COMPARE_RANGE_REASON,
        ["", False, "", "No comparison"],
        ["previous", False, "", "Previous period: then"],
        ["year", True, COMPARE_RANGE_REASON, "A year earlier"],
    ]
    assert ev.page.input_value("#compare_choice") == "year"
    # A form the server cannot date at all: neither choice is offered, and both say why.
    answers.pop(0)
    ev.page.select_option("#grain", "week")
    ev.page.wait_for_timeout(300)
    why = "Start date must be on or before end date."
    assert ev.page.evaluate(read)[1:] == [
        ["", False, "", "No comparison"],
        ["previous", True, why, "Previous period"],
        ["year", True, why, "A year earlier"],
    ]
    assert ev.errors == []


def test_the_closed_control_reads_the_name_and_the_list_carries_the_dates(new_page, base_url):
    ev = _open(new_page, base_url, {**COMPARED, "compare": ""}, run=_answer(_rows()))
    read = """() => { const el = document.getElementById("compare_choice"); return {
      shown: el.selectedOptions[0].textContent, title: el.title,
      texts: [...el.options].map((o) => o.textContent), width: el.getBoundingClientRect().width,
      keys: ["compare", "compare_n", "compare_unit"].map((k) => payload()[k]) }; }"""
    start = ev.page.evaluate(read)
    assert (start["shown"], start["title"], start["width"]) == ("No comparison", "", 152)
    assert start["texts"][1].startswith("Previous period: ")
    full = start["texts"][1:]

    # A pick: the name alone when closed, its dates one hover away.
    ev.page.select_option("#compare_choice", "previous")
    picked = ev.page.evaluate(read)
    assert (picked["shown"], picked["title"], picked["width"]) == ("Previous period", full[0], 152)
    assert picked["texts"] == ["No comparison", "Previous period", full[1]]
    assert picked["keys"][0] == "previous"

    # About to open: every choice carries its dates, and the control does not grow.
    ev.page.dispatch_event("#compare_choice", "pointerdown")
    opened = ev.page.evaluate(read)
    assert (opened["texts"], opened["width"]) == (["No comparison", *full], 152)
    # The click that closes the list again, with nothing picked, leaves the name.
    ev.page.dispatch_event("#compare_choice", "pointerdown")
    assert ev.page.evaluate(read)["shown"] == "Previous period"
    ev.page.dispatch_event("#compare_choice", "pointerdown")
    ev.page.focus("#compare_choice")
    ev.page.evaluate("() => document.getElementById('compare_choice').blur()")
    assert ev.page.evaluate(read)["shown"] == "Previous period"
    ev.page.click("#compare_choice")
    assert ev.page.evaluate(read)["texts"] == ["No comparison", *full]
    ev.page.click("#compare_choice")
    assert ev.page.evaluate(read)["shown"] == "Previous period"
    # The list takes the key that dismisses it; the control still returns to the name.
    for close in ("Escape", "Enter"):
        ev.page.focus("#compare_choice")
        ev.page.keyboard.press("Space")
        assert ev.page.evaluate(read)["texts"] == ["No comparison", *full]
        ev.page.keyboard.press(close)
        assert ev.page.evaluate(read)["shown"] == "Previous period", close

    # The keyboard: an arrow on the focused control picks the next choice.
    ev.page.focus("#compare_choice")
    ev.page.keyboard.press("ArrowDown")
    keyed = ev.page.evaluate(read)
    assert (keyed["shown"], keyed["title"]) == ("A year earlier", full[1])
    assert keyed["texts"] == ["No comparison", full[0], "A year earlier"]
    assert keyed["keys"] == ["offset", "52", "week"]
    ev.page.keyboard.press("Alt+ArrowDown")
    assert ev.page.evaluate(read)["texts"] == ["No comparison", *full]
    ev.page.keyboard.press("Escape")
    ev.run_query()
    sent = ev.run_calls[-1]
    assert (sent["compare"], sent["compare_n"], sent["compare_unit"]) == ("offset", "52", "week")
    assert ev.page.evaluate(read)["shown"] == "A year earlier"
    assert ev.errors == []


CLOSINGS = {
    "click, Escape": ["click", "Escape"],
    # Some builds hand the control Escape's press as well as its release.
    "click, Escape pressed on the control": ["pointerdown-event", "escape-events"],
    "click, click": ["click", "click"],
    "click, click elsewhere": ["click", "elsewhere"],
    "Space, Escape": ["focus", "Space", "Escape"],
    "Space, Enter": ["focus", "Space", "Enter"],
    "Alt+ArrowDown, Escape": ["focus", "Alt+ArrowDown", "Escape"],
    "click, pick another option": ["click", "ArrowDown", "Enter"],
    "click, pick the same option": ["click", "Enter"],
    "Tab in, Tab out": ["before", "Tab", "Tab"],
}


# With no pause a key can land on the control before its list has opened.
@pytest.mark.parametrize("pause_ms", [0, 100])
@pytest.mark.parametrize("steps", CLOSINGS.values(), ids=CLOSINGS.keys())
def test_however_the_list_closes_the_control_reads_the_name(new_page, base_url, steps, pause_ms):
    ev = _open(new_page, base_url, COMPARED)
    read = """() => { const el = document.getElementById("compare_choice");
      return [el.selectedOptions[0].textContent, el.getBoundingClientRect().width, el.title]; }"""
    assert ev.page.evaluate(read)[0] == "Previous period"
    dated = ev.page.evaluate(read)[2]
    assert dated.startswith("Previous period: ")
    for step in steps:
        if step == "click":
            ev.page.click("#compare_choice")
        elif step == "escape-events":
            for kind in ("keydown", "keyup"):
                ev.page.dispatch_event("#compare_choice", kind, {"key": "Escape", "bubbles": True})
        elif step == "pointerdown-event":
            ev.page.dispatch_event("#compare_choice", "pointerdown")
        elif step == "elsewhere":
            ev.page.click("h1")
        elif step == "focus":
            ev.page.focus("#compare_choice")
        elif step == "before":
            ev.page.focus("#range_choice")
        else:
            ev.page.keyboard.press(step)
        ev.page.wait_for_timeout(pause_ms)
    ev.page.wait_for_timeout(100)
    shown, width, _title = ev.page.evaluate(read)
    assert shown in ("Previous period", "A year earlier") and width == 152
    assert ev.errors == []
