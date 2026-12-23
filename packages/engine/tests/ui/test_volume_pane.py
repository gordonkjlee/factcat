"""The event volume pane in a real browser. The warehouse is never asked.

/api/run and /api/volume are intercepted with hand-written answers, so what is
asserted is the page: the bars sit under the chart's points, the panel never
holds the chart up, its failure leaves the chart drawn, and a closed pane runs
no job.
"""

from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

MAPPING = {
    "kind": "bigquery",
    "project": "proj-a",
    "location": "EU",
    "table": "proj-a.analytics.events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "event_column": "event_name",
    "grain": "day",
    "range_mode": "last",
    "range_n": 7,
    "range_unit": "day",
    "include_current": True,
    "series": [{"event": "signup_completed", "measure": "uniques"}],
}
# Relative to the run: the page draws whatever days the answer names.
DAYS = [(date.today() - timedelta(days=7 - i)).isoformat() for i in range(8)]


def _run_answer() -> dict:
    rows = [{"bucket": d, "value": v, "incomplete": i == 7}
            for i, (d, v) in enumerate(zip(DAYS, [40, 42, 41, 0, 39, 44, 40, 12]))]
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False, "limit": 1000}


def _volume_answer(**extra) -> dict:
    counts = [50, 52, 51, 0, 49, 55, 50, 14]
    rows = []
    for i, (d, n) in enumerate(zip(DAYS, counts)):
        rows.append({
            "bucket": d, "event": "signup_completed", "rows": n, "incomplete": i == 7,
            "flag": "empty" if n == 0 else None, "typical": 50.5 if i < 7 else None, "same_weekday": False,
        })
    body = {
        "ok": True, "sql": "SELECT 1", "grain": "day", "week_start": "monday",
        "names": [{"event": "signup_completed", "card": 0}], "rows": rows,
        "note": [{"text": "Unusual: "}, {"event": "signup_completed"}, {"text": " on a day, no rows."}],
        "unusual": 1, "truncated": False, "limit": 1000,
    }
    body.update(extra)
    return body


class EventsPage:
    def __init__(self, page, *, volume=None, volume_delay_ms=0, run=None):
        self.page = page
        self.volume_calls: list[dict] = []
        self.run_calls: list[dict] = []
        self.errors: list[str] = []
        self.volume = volume or _volume_answer()
        self.run = run or _run_answer()
        self.volume_delay_ms = volume_delay_ms
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("**/api/run", self._run)
        page.route("**/api/volume", self._volume)
        page.route("**/api/estimate", self._json({"ok": True, "bytes": None, "cap": None, "over_cap": False, "supported": False}))
        page.route("**/api/sql", self._json({"ok": True, "sql": "SELECT 1"}))
        page.route("**/api/save", self._json({"ok": True}))
        # The catalog lists load on open; answer them here so the server asks no warehouse.
        page.route("**/api/event_values", self._json({"ok": True, "values": ["signup_completed"]}))
        page.route("**/api/columns", self._json({"ok": True, "columns": []}))

    @staticmethod
    def _json(body):
        def handler(route):
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        return handler

    def _run(self, route):
        self.run_calls.append(json.loads(route.request.post_data or "{}"))
        status = 200 if self.run.get("ok") else 400
        route.fulfill(status=status, content_type="application/json", body=json.dumps(self.run))

    def _volume(self, route):
        self.volume_calls.append(json.loads(route.request.post_data or "{}"))
        if self.volume_delay_ms:
            self.page.wait_for_timeout(self.volume_delay_ms)
        status = 200 if self.volume.get("ok") else 400
        route.fulfill(status=status, content_type="application/json", body=json.dumps(self.volume))

    def run_query(self):
        self.page.click("#run")
        self.page.wait_for_function("document.getElementById('run').textContent === 'Run'")
        self.page.wait_for_timeout(300)


def _open(new_page, base_url, mapping=None, **kw) -> EventsPage:
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping or MAPPING), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1000})
    events = EventsPage(page, **kw)
    page.goto(base_url + "/events")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    return events


def test_bars_sit_under_the_chart_points(new_page, base_url):
    ev = _open(new_page, base_url)
    ev.run_query()
    got = ev.page.evaluate("""() => {
      const c = chart, v = volumeChart;
      const pts = c.getDatasetMeta(0).data.map((p) => p.x);
      const bars = v.getDatasetMeta(0).data.map((b) => b.x);
      const left = (el) => el.canvas.getBoundingClientRect().left;
      return {pts: pts.map((x) => x + left(c)), bars: bars.map((x) => x + left(v)),
              labels: [c.data.labels, v.data.labels]};
    }""")
    assert got["labels"][0] == got["labels"][1]
    assert len(got["bars"]) == len(got["pts"]) == len(DAYS)
    for p, b in zip(got["pts"], got["bars"]):
        assert abs(p - b) <= 1, (p, b)
    assert ev.errors == []


def test_the_panel_runs_with_the_chart_and_names_the_flagged_period(new_page, base_url):
    ev = _open(new_page, base_url)
    ev.run_query()
    assert len(ev.volume_calls) == 1 and len(ev.run_calls) == 1
    assert ev.page.inner_text("#volume-summary") == "1 unusual day"
    assert "signup_completed" in ev.page.inner_text("#volume-note")
    # The flagged day bands the chart and adds a tooltip line there.
    lines = ev.page.evaluate(f"() => volumeChartLines(bucketLabel({json.dumps(DAYS[3])}))")
    assert lines == ["Event volume: signup_completed 0 rows (usually ~51)"]
    assert ev.page.evaluate("() => !document.getElementById('copy-volume').disabled")


def test_a_closed_pane_runs_nothing_and_says_so(new_page, base_url):
    ev = _open(new_page, base_url, mapping={**MAPPING, "pane_volume_open": False})
    assert ev.page.inner_text("#volume-summary") == "Not counted while this panel is closed."
    ev.run_query()
    assert ev.volume_calls == [] and len(ev.run_calls) == 1
    assert ev.run_calls[0]["volume_open"] is False


def test_the_panels_failure_leaves_the_chart_drawn(new_page, base_url):
    ev = _open(new_page, base_url, volume={"ok": False, "error": "Access Denied: Table spoke_b."})
    ev.run_query()
    assert ev.page.evaluate("() => !!chart && !document.getElementById('chart').hidden")
    text = ev.page.inner_text("#volume-fail")
    assert text == "Event volume did not run: Access Denied: Table spoke_b. The chart is unaffected."
    assert ev.page.evaluate("() => document.getElementById('copy-volume').disabled")


def test_the_charts_failure_skips_the_panel(new_page, base_url):
    ev = _open(new_page, base_url, run={"ok": False, "error": "Syntax error", "sql": "SELECT 1"})
    ev.run_query()
    ev.page.wait_for_timeout(300)
    assert ev.page.inner_text("#volume-empty") == "Not counted: the chart did not run."
    assert ev.page.is_hidden("#volume-canvas")


def test_the_chart_does_not_wait_for_the_panel(new_page, base_url):
    ev = _open(new_page, base_url, volume_delay_ms=1500)
    ev.page.click("#run")
    ev.page.wait_for_function("!!chart", timeout=1200)
    assert ev.page.is_visible("#volume-loading")
    ev.page.wait_for_function("volumeState === 'ready'", timeout=5000)


def test_rows_stack_in_card_order_top_down(new_page, base_url):
    names = ["signup_completed", "invoice_paid", "invoice_retried"]
    rows = [
        {"bucket": d, "event": n, "rows": 10 * (k + 1), "incomplete": False, "flag": None,
         "typical": None, "same_weekday": False}
        for d in DAYS for k, n in enumerate(names)
    ]
    volume = _volume_answer(names=[{"event": n, "card": i} for i, n in enumerate(names)], rows=rows,
                            note=None, unusual=0)
    ev = _open(new_page, base_url, volume=volume)
    ev.run_query()
    tops = ev.page.evaluate("""() => volumeChart.data.datasets.map(
      (d) => [d.label, volumeChart.scales[d.yAxisID].top])""")
    assert [n for n, _top in sorted(tops, key=lambda t: t[1])] == names
    assert ev.page.inner_text("#volume-summary") == ""
    assert ev.page.is_hidden("#volume-note")


def test_a_row_is_two_point_four_rem(new_page, base_url):
    names = ["signup_completed", "invoice_paid", "invoice_retried"]
    rows = [
        {"bucket": d, "event": n, "rows": 10, "incomplete": False, "flag": None,
         "typical": None, "same_weekday": False}
        for d in DAYS for n in names
    ]
    ev = _open(new_page, base_url, volume=_volume_answer(
        names=[{"event": n, "card": i} for i, n in enumerate(names)], rows=rows, note=None, unusual=0))
    ev.run_query()
    got = ev.page.evaluate("""() => {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      const heights = volumeChart.data.datasets.map((d) => volumeChart.scales[d.yAxisID].height);
      return {rem, heights};
    }""")
    for h in got["heights"]:
        assert abs(h - 2.4 * got["rem"]) <= 0.25, got


@pytest.mark.parametrize(("chart", "volume", "table", "shown"), [
    (True, True, True, True),
    (True, True, False, True),
    (True, False, True, True),
    (True, False, False, False),
    (False, True, True, False),
])
def test_the_resize_handle_follows_the_chart_and_the_next_open_pane(new_page, base_url, chart, volume, table, shown):
    ev = _open(new_page, base_url)
    for name, want in (("chart", chart), ("volume", volume), ("table", table)):
        if ev.page.evaluate(f"() => paneFor('{name}').classList.contains('closed')") == want:
            ev.page.click(f".pane-toggle[data-pane='{name}']")
    assert ev.page.evaluate("() => !document.getElementById('row-divider').hidden") is shown


def test_the_tooltip_and_the_sentence_round_a_half_alike(new_page, base_url):
    from datetime import date as _date

    from factcat_app.query import volume_note

    row = {"bucket": DAYS[2], "event": "e", "rows": 100, "incomplete": False,
           "flag": "low", "typical": 292.5, "same_weekday": False}
    ev = _open(new_page, base_url)
    tip = ev.page.evaluate(f"() => volumeUsual({json.dumps(row)})")
    sentence = volume_note([row], "day", _date.today())[2]["text"]
    assert tip == "usually ~293" and "usually ~293 " in sentence


def _rgb(hexcolor):
    return [int(hexcolor[i:i + 2], 16) for i in (1, 3, 5)]


def _nearer(rgb, one, other):
    """True when the pixel is nearer ``one`` than ``other`` (edges antialias)."""
    dist = lambda c: sum((a - b) ** 2 for a, b in zip(rgb, _rgb(c)))  # noqa: E731
    return dist(one) < dist(other)


def test_only_a_flagged_empty_period_has_an_ochre_stub(new_page, base_url):
    """A sparse event's quiet days are normal: slate stubs, one ochre spike.
    A busy event's flagged empty day keeps its ochre stub."""
    sparse = [0, 10, 0, 0, 10, 0, 30, 0]
    busy = [50, 52, 0, 49, 55, 50, 51, 14]
    rows = []
    for i, d in enumerate(DAYS):
        rows.append({"bucket": d, "event": "refund_issued", "rows": sparse[i], "incomplete": i == 7,
                     "flag": "high" if i == 6 else None, "typical": 10.0, "same_weekday": False})
        rows.append({"bucket": d, "event": "signup_completed", "rows": busy[i], "incomplete": i == 7,
                     "flag": "empty" if i == 2 else None, "typical": 50.5, "same_weekday": False})
    names = [{"event": "refund_issued", "card": 0}, {"event": "signup_completed", "card": 0}]
    ev = _open(new_page, base_url, volume=_volume_answer(names=names, rows=rows, note=None, unusual=2))
    ev.run_query()
    got = ev.page.evaluate("""() => {
      const c = volumeChart, g = c.canvas.getContext("2d"), r = window.devicePixelRatio || 1;
      return c.data.datasets.map((d, i) => {
        const s = c.scales[d.yAxisID];
        return c.getDatasetMeta(i).data.map((b, j) => d.data[j] === 0
          ? Array.from(g.getImageData(Math.round(b.x * r), Math.round((s.bottom - 1) * r), 1, 1).data).slice(0, 3)
          : null);
      });
    }""")
    ochre = ev.page.evaluate("() => cssToken('--fc-ochre', '#C4841D')")
    slate = ev.page.evaluate("() => cssToken('--fc-slate', '#5C6B73')")
    refund, signup = got
    # The partial last day draws no stub.
    quiet = [px for px in refund[:7] if px is not None]
    assert len(quiet) == 4 and all(_nearer(px, slate, ochre) for px in quiet), quiet
    assert _nearer(signup[2], ochre, slate), signup[2]


def _band_alpha(page, day):
    """Alpha of the chart canvas just inside the band at ``day``, clear of the grid line."""
    return page.evaluate(f"""() => {{
      const c = chart, x = c.scales.x, i = c.data.labels.indexOf(bucketLabel({json.dumps(day)}));
      const step = Math.abs(x.getPixelForValue(1) - x.getPixelForValue(0));
      const r = window.devicePixelRatio || 1;
      const px = c.canvas.getContext("2d").getImageData(
        Math.round((x.getPixelForValue(i) + step / 4) * r), Math.round((c.chartArea.top + 4) * r), 1, 1).data;
      return px[3];
    }}""")


def test_a_run_with_the_pane_closed_drops_the_old_panel(new_page, base_url):
    ev = _open(new_page, base_url)
    ev.run_query()
    flagged = DAYS[3]
    assert _band_alpha(ev.page, flagged) > 0
    ev.page.click(".pane-toggle[data-pane='volume']")
    ev.page.wait_for_timeout(200)
    # Closing alone takes the band down: a closed pane marks nothing.
    assert _band_alpha(ev.page, flagged) == 0
    ev.run_query()
    assert len(ev.volume_calls) == 1
    assert _band_alpha(ev.page, flagged) == 0
    assert ev.page.evaluate(f"() => volumeChartLines(bucketLabel({json.dumps(flagged)}))") == []
    ev.page.click(".pane-toggle[data-pane='volume']")
    ev.page.wait_for_timeout(200)
    assert ev.page.inner_text("#volume-empty") == "Runs with the chart."
    assert ev.page.is_hidden("#volume-canvas")


def test_an_empty_partial_period_draws_a_hatched_stub(new_page, base_url):
    # The top row: the bottom row's baseline is the x axis's own border.
    rows = [{"bucket": d, "event": n, "rows": 0 if i == 7 else 50, "incomplete": i == 7,
             "flag": None, "typical": None, "same_weekday": False}
            for i, d in enumerate(DAYS) for n in ("signup_completed", "invoice_paid")]
    names = [{"event": "signup_completed", "card": 0}, {"event": "invoice_paid", "card": 1}]
    ev = _open(new_page, base_url, volume=_volume_answer(names=names, rows=rows, note=None, unusual=0))
    ev.run_query()
    painted = ev.page.evaluate("""() => {
      const c = volumeChart, s = c.scales[c.data.datasets[0].yAxisID];
      const b = c.getDatasetMeta(0).data[7], r = window.devicePixelRatio || 1;
      const w = Math.max(1, Math.floor(b.width * r));
      const d = c.canvas.getContext("2d").getImageData(
        Math.round((b.x - b.width / 2) * r), Math.round((s.bottom - 1) * r), w, 1).data;
      let n = 0;
      for (let k = 3; k < d.length; k += 4) if (d[k] > 0) n += 1;
      return n;
    }""")
    assert painted > 0


def test_hovering_one_row_leaves_the_other_rows_untinted(new_page, base_url):
    names = ["signup_completed", "invoice_paid"]
    rows = [{"bucket": d, "event": n, "rows": 50, "incomplete": False, "flag": None,
             "typical": None, "same_weekday": False} for d in DAYS for n in names]
    ev = _open(new_page, base_url, volume=_volume_answer(
        names=[{"event": n, "card": i} for i, n in enumerate(names)], rows=rows, note=None, unusual=0))
    ev.run_query()
    probe = """() => {
      const c = volumeChart, r = window.devicePixelRatio || 1, g = c.canvas.getContext("2d");
      const pick = (i) => c.getDatasetMeta(i).data[3];
      const other = pick(1);
      const px = Array.from(g.getImageData(Math.round(other.x * r), Math.round((other.y + 3) * r), 1, 1).data);
      const own = pick(0);
      return {px, hover: {x: own.x, y: own.y + 3}, rect: c.canvas.getBoundingClientRect()};
    }"""
    before = ev.page.evaluate(probe)
    box = before["rect"]
    ev.page.mouse.move(box["x"] + before["hover"]["x"], box["y"] + before["hover"]["y"])
    ev.page.wait_for_timeout(300)
    after = ev.page.evaluate(probe)
    assert after["px"] == before["px"]
