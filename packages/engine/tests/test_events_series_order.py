"""Overlay series keep card order, and saved cards come back as they were saved.

Mutations that must fail here: drop ``series_order`` from the run body; sort
``seriesNames`` by first arrival instead of rank; colour lines by position
instead of card; drop ``series`` from the page's ``saved`` seed (cards then
reload as one any-of group); take the chart's axis from the first appearance of
a period in card order (``chartLabels`` without its sort).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import QueryResult
from factcat_app.main import APP_DIR, app
from tests._node import require_node

TEMPLATE = Path(APP_DIR) / "templates" / "index.html"

MAPPING = {
    "project": "p",
    "location": "EU",
    "table": "analytics.events",
    "dataset": "analytics",
    "table_name": "events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "event_column": "event_name",
    "grain": "day",
    "lookback_days": 30,
}
CARDS = [
    {"event": "page_view", "filters": [], "measure": "active", "window_days": 1},
    {"event": "page_view", "filters": [], "measure": "active", "window_days": 7},
    {"event": "page_view", "filters": [], "measure": "active", "window_days": 30},
    {
        "kind": "any_of",
        "members": [
            {"event": "signup", "filters": []},
            {"event": "checkout", "filters": []},
        ],
        "measure": "total",
    },
    {"event": "checkout", "filters": [], "measure": "uniques"},
]
LABELS = [
    "page_view · Daily active users (1 day)",
    "page_view · Weekly active users (7 days)",
    "page_view · Monthly active users (30 days)",
    "signup or checkout",
    "checkout",
]


_INCLUDE = re.compile(r"""^\{%[^%]*%\}\{% include "([^"]+)" %\}$|^\{% include "([^"]+)" %\}$""", re.M)


def _page_source() -> str:
    """index.html with its component includes inlined, as the page is served."""
    def inline(match: re.Match) -> str:
        name = match.group(1) or match.group(2)
        text = (TEMPLATE.parent / name).read_text(encoding="utf-8")
        return _INCLUDE.sub(inline, re.sub(r"\A\{#-?.*?-?#\}\n?", "", text, flags=re.S))

    return _INCLUDE.sub(inline, TEMPLATE.read_text(encoding="utf-8"))


def _ordering(source: str) -> list[str]:
    """The page's line-ordering helpers, at the default order."""
    return ['function legendOrder() { return "largest"; }',
            *(_js_function(source, n) for n in ("isOtherLine", "lineWithin", "orderedNames"))]


def _js_function(source: str, name: str) -> str:
    """A top-level function of the page, verbatim: from its line to the closing brace."""
    match = re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M)
    assert match, f"{name} not found in the page"
    return match.group(0)


def _node(script: str):
    out = subprocess.run(
        [require_node(), "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return json.loads(out.stdout)


def test_run_returns_series_order_in_card_order(monkeypatch, tmp_path):
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    # The warehouse's order is not the cards': last card first.
    warehouse.run.return_value = QueryResult(
        rows=[
            {"bucket": "2026-01-05", "series": label, "fc_roll": 0, "value": 1}
            for label in reversed(LABELS)
        ]
    )
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    res = TestClient(app).post("/api/run", json={**MAPPING, "series": CARDS})
    body = res.json()
    assert body["ok"] is True, body
    assert body["series_order"] == LABELS
    # Each name is the literal its arm emits as `series`, arm by arm.
    sql = warehouse.run.call_args.args[0]
    at = [sql.index(f"'{label}' AS series") for label in LABELS]
    assert at == sorted(at)


def test_single_series_run_has_no_order(monkeypatch, tmp_path):
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[{"bucket": "2026-01-05", "value": 1}])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/run", json={**MAPPING, "series": CARDS[:1]}).json()
    assert body["series_order"] == []


def test_page_orders_rows_by_the_runs_series_order():
    source = _page_source()
    assert "seriesOrder = Array.isArray(data.series_order)" in source
    assert "tableRows = orderRowsByCard(" in source
    assert "const names = seriesNames();" in _js_function(source, "drawChart")


@pytest.mark.parametrize("grain", ["day", "day_of_week"])
def test_legend_and_table_follow_card_order(grain):
    """Cards Daily, Weekly, Monthly whose rows arrive Monthly, Daily, Weekly
    draw and tabulate as Daily, Weekly, Monthly; inside a card, groups of equal size read A to Z."""
    source = _page_source()
    order = ["Daily", "Weekly", "Monthly", "Daily · x"]
    arrived = [
        ("Monthly", "b1"), ("Daily · US", "b1"), ("Daily · DE", "b1"), ("Weekly", "b1"),
        ("Daily · x · US", "b1"),
        ("Monthly", "b2"), ("Weekly", "b2"), ("Daily · US", "b2"), ("Daily · DE", "b2"),
        ("Daily · x · US", "b2"),
    ]
    if grain == "day_of_week":
        # Cyclic rows may arrive line by line; the order must not depend on it.
        first = [s for s, _ in arrived]
        arrived.sort(key=lambda r: first.index(r[0]))
    script = "\n".join(
        [
            "let tableRows = [];",
            f"let seriesOrder = {json.dumps(order)};",
            f"function resultGrain() {{ return {json.dumps(grain)}; }}",
            _js_function(source, "isCyclicGrain"),
            _js_function(source, "seriesRank"),
            *_ordering(source),
            _js_function(source, "orderRowsByCard"),
            _js_function(source, "seriesNames"),
            f"const raw = {json.dumps(arrived)};",
            "tableRows = orderRowsByCard(raw.map(([s, b]) => ({ series: s, bucketRaw: b, rank: seriesRank(s) })));",
            "console.log(JSON.stringify({ names: seriesNames(), table: tableRows.map((r) => [r.series, r.bucketRaw]) }));",
        ]
    )
    got = _node(script)
    assert got["names"] == ["Daily · DE", "Daily · US", "Weekly", "Monthly", "Daily · x · US"]
    lines = ["Daily · DE", "Daily · US", "Weekly", "Monthly", "Daily · x · US"]
    if grain == "day_of_week":
        want = [[s, b] for s in lines for b in ("b1", "b2")]
    else:
        want = [[s, b] for b in ("b1", "b2") for s in lines]
    assert got["table"] == want


@pytest.mark.parametrize(
    ("order", "arrived"),
    [
        # An overlay cut by the row limit: the first card has no Sunday row.
        (["Daily", "Weekly"], [("Weekly", "6"), ("Daily", "0"), ("Weekly", "0"), ("Daily", "3")]),
        # One card with groups.
        ([], [("US", "6"), ("DE", "6"), ("US", "0"), ("DE", "3")]),
    ],
)
def test_a_cyclic_axis_keeps_the_runs_period_order(order, arrived):
    source = _page_source()
    script = "\n".join(
        [
            f"let seriesOrder = {json.dumps(order)};",
            'function resultGrain() { return "day_of_week"; }',
            _js_function(source, "isCyclicGrain"),
            _js_function(source, "seriesRank"),
            *_ordering(source),
            _js_function(source, "orderRowsByCard"),
            _js_function(source, "chartLabels"),
            f"const raw = {json.dumps(arrived)};",
            "const rows = orderRowsByCard(raw.map(([s, b]) =>"
            " ({ series: s, bucket: 'd' + b, bucketRaw: b, rank: seriesRank(s) })));",
            "console.log(JSON.stringify(chartLabels(rows)));",
        ]
    )
    assert _node(script) == ["d6", "d0", "d3"]
    assert "const labels = chartLabels(shown);" in _js_function(source, "drawChart")


@pytest.mark.parametrize(
    ("grain", "order", "arrived"),
    [
        # A time grain, overlay: the second card has a period the first lacks.
        ("day", ["Daily", "Weekly"], [("Weekly", "b1"), ("Daily", "b2"), ("Weekly", "b2"), ("Weekly", "b3"), ("Daily", "b3")]),
        # A time grain, one card with groups, a group missing a period.
        ("week", [], [("US", "b1"), ("DE", "b1"), ("US", "b2"), ("DE", "b3"), ("US", "b3")]),
        # A whole cycle, every line filled in cycle order, as an uncut run returns it.
        ("day_of_week", ["Daily", "Weekly"], [(s, b) for b in ("6", "0", "1") for s in ("Weekly", "Daily")]),
    ],
)
def test_an_uncut_chart_keeps_the_axis_it_had(grain, order, arrived):
    """The axis is each period's first appearance in the ordered rows, as before."""
    source = _page_source()
    script = "\n".join(
        [
            f"let seriesOrder = {json.dumps(order)};",
            f"function resultGrain() {{ return {json.dumps(grain)}; }}",
            _js_function(source, "isCyclicGrain"),
            _js_function(source, "seriesRank"),
            *_ordering(source),
            _js_function(source, "orderRowsByCard"),
            _js_function(source, "chartLabels"),
            f"const raw = {json.dumps(arrived)};",
            "const rows = orderRowsByCard(raw.map(([s, b]) =>"
            " ({ series: s, bucket: 'd' + b, bucketRaw: b, rank: seriesRank(s) })));",
            "const first = [];",
            "for (const r of rows) if (!first.includes(r.bucket)) first.push(r.bucket);",
            "console.log(JSON.stringify({ labels: chartLabels(rows), first }));",
        ]
    )
    got = _node(script)
    assert got["labels"] == got["first"]
    assert got["labels"] == ["d" + b for b in dict.fromkeys(b for _s, b in arrived)]


@pytest.mark.parametrize(
    ("grain", "want"),
    [("day", " (most recent)"), ("hour", " (most recent)"), ("day_of_week", ""), ("hour_of_day", "")],
)
def test_the_limit_note_claims_most_recent_only_where_the_cut_is(grain, want):
    source = _page_source()
    script = "\n".join(
        [
            f"function resultGrain() {{ return {json.dumps(grain)}; }}",
            _js_function(source, "isCyclicGrain"),
            _js_function(source, "limitNoteScope"),
            "console.log(JSON.stringify(limitNoteScope()));",
        ]
    )
    assert _node(script) == want
    assert "limitNoteScope()" in _js_function(source, "showLimitNote")


def test_card_one_leads_the_legend_when_its_first_row_comes_late():
    source = _page_source()
    script = "\n".join(
        [
            "let tableRows = [];",
            'let seriesOrder = ["Daily", "Weekly"];',
            'function resultGrain() { return "day"; }',
            _js_function(source, "isCyclicGrain"),
            _js_function(source, "seriesRank"),
            *_ordering(source),
            _js_function(source, "orderRowsByCard"),
            _js_function(source, "seriesNames"),
            'const raw = [["Weekly", "b1"], ["Weekly", "b2"], ["Daily", "b2"]];',
            "tableRows = orderRowsByCard(raw.map(([s, b]) => ({ series: s, bucketRaw: b, rank: seriesRank(s) })));",
            "console.log(JSON.stringify(seriesNames()));",
        ]
    )
    assert _node(script) == ["Daily", "Weekly"]


def test_saved_cards_reload_as_saved(monkeypatch, tmp_path):
    """Three separate cards on one event come back as three cards, and an
    any-of group comes back as one group: save, render the page, seed it."""
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    client = TestClient(app)
    assert client.post("/api/save", json={**MAPPING, "series": CARDS}).json()["ok"] is True
    html = client.get("/events").text
    seed = re.search(r"^const saved = \{.*?^\};$", html, re.S | re.M)
    assert seed, "the page's saved seed is missing"
    source = _page_source()
    script = "\n".join(
        [
            seed.group(0),
            _js_function(source, "savedEventNames"),
            _js_function(source, "formMeasureValue"),
            _js_function(source, "savedMeasureFields"),
            _js_function(source, "withMeasure"),
            # Stand-ins for the DOM builders: record what each card would hold.
            "const built = [];",
            "function addEventCard(u) { built.push({ event: u.event, measure: u.measure }); }",
            "function addAnyOf(members, u) {"
            " built.push({ kind: 'any_of', members: members.map((m) => m.event), measure: u.measure }); }",
            _js_function(source, "seedSeries"),
            "seedSeries();",
            "console.log(JSON.stringify(built));",
        ]
    )
    assert _node(script) == [
        {"event": "page_view", "measure": "active_1"},
        {"event": "page_view", "measure": "active_7"},
        {"event": "page_view", "measure": "active_30"},
        {"kind": "any_of", "members": ["signup", "checkout"], "measure": "total"},
        {"event": "checkout", "measure": "uniques"},
    ]


@pytest.mark.parametrize(
    ("order", "rows", "want"),
    [
        # Card two came back empty: card three keeps the third colour.
        (["A", "B", "C"], ["A", "C"], [0, 2]),
        # Under a breakdown a card has several lines, coloured in turn.
        (["A", "B"], ["A · US", "A · DE", "B · US"], [0, 1, 2]),
        # One series: its groups are coloured in turn.
        ([], ["US", "DE"], [0, 1]),
    ],
)
def test_a_card_keeps_its_colour_when_another_comes_back_empty(order, rows, want):
    source = _page_source()
    assert "SERIES_COLORS[slots[i] % SERIES_COLORS.length]" in _js_function(source, "drawChart")
    script = "\n".join(
        [
            "let tableRows = [];",
            f"let seriesOrder = {json.dumps(order)};",
            _js_function(source, "seriesRank"),
            *_ordering(source),
            _js_function(source, "seriesNames"),
            _js_function(source, "seriesColorSlots"),
            f"tableRows = {json.dumps(rows)}.map((s) => ({{ series: s, rank: seriesRank(s) }}));",
            "console.log(JSON.stringify(seriesColorSlots(seriesNames())));",
        ]
    )
    assert _node(script) == want


def test_a_row_belongs_to_the_card_with_the_longest_matching_label():
    """An Active card's label starts with a plain card's label on the same event."""
    source = _page_source()
    active = "page_view · Daily active users (1 day)"
    script = "\n".join(
        [
            f"let seriesOrder = {json.dumps([active, 'page_view'])};",
            _js_function(source, "seriesRank"),
            "console.log(JSON.stringify(["
            f"seriesRank({json.dumps(active + ' · US')}), seriesRank('page_view · US'),"
            f" seriesRank({json.dumps(active)}), seriesRank('page_view')]));",
        ]
    )
    assert _node(script) == [0, 1, 0, 1]


def test_a_card_head_wraps_before_it_squeezes_the_event_name():
    """With a measure and Remove beside it, the event select kept a zero floor
    and collapsed to a sliver once a second card showed Remove."""
    source = _page_source()
    head = re.search(r"^\s*\.event-card-head \{([^}]*)\}", source, re.M)
    name = re.search(r"^\s*\.event-card-head \.event-card-name[,\s][^{]*\{([^}]*)\}", source, re.M)
    assert head and name
    assert "flex-wrap: wrap" in head.group(1)
    floor = re.search(r"min-width:\s*([\d.]+)rem", name.group(1))
    assert floor and float(floor.group(1)) >= 6


def test_an_overlay_title_names_each_event_once():
    """Three Active cards on page_view title as one page_view, not three."""
    source = _page_source()
    script = "\n".join(
        [
            'const rangeChoiceEl = { selectedOptions: [{ textContent: "Last 7 days" }] };',
            'function measureTitle() { return "Active users"; }',
            'function chartBreakdownSlots() { return []; }',
            'function collectSeries() { return [{ event: "page_view" }, { event: "page_view" },'
            ' { kind: "any_of", members: [{ event: "signup" }, { event: "page_view" }] }, { event: "page_view" }]; }',
            _js_function(source, "defaultTitle"),
            "console.log(JSON.stringify(defaultTitle()));",
        ]
    )
    assert _node(script) == "Active users · page_view · signup or page_view · Last 7 days"
