"""A line keeps its colour by name on this report, and a colour can be picked.

/api/run is answered by hand, so what is asserted is the page and what it keeps
in the working copy and the saved report.

Mutations that must fail:
- colour by place again (``lineColor`` ignores the map) -> test_a_name_keeps_its_colour_when_another_line_leaves
- a run's own colours mark a saved report changed (picks-only essence dropped) -> test_a_run_alone_leaves_a_saved_report_saved
- a pick leaves the automatic line on its colour -> test_a_pick_moves_the_automatic_line_that_had_its_colour
- the 40-name cap drops a pick -> test_the_map_keeps_forty_names_and_every_pick
"""

from __future__ import annotations

import json

import pytest

from factcat_app import reports
from factcat_app.config import load

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

PALETTE = "() => SERIES_COLORS"
COLOURS = "() => Object.fromEntries(Chart.getChart('chart').data.datasets.map((d) => [d.label, d.borderColor]))"


def _answer(plans):
    rows = [{"bucket": d, "value": v, "incomplete": False, "plan": p} for d in DAYS[-3:] for p, v in plans.items()]
    return {"ok": True, "sql": "SELECT 1", "rows": rows, "series_order": [], "truncated": False, "limit": 1000}


THREE = {"business": 90, "free": 60, "team": 30}


def _run(ev, plans):
    ev.run = _answer(plans)
    ev.run_query()
    ev.page.wait_for_timeout(600)


def _open_menu(page):
    if page.is_hidden("#format-pop .format-body"):
        page.click("#format-pop > summary")


def _pick(page, name, index):
    _open_menu(page)
    page.click(f'#line-colour-list li[data-name="{name}"] button.line-colour')
    page.click(f'#line-colour-list li[data-name="{name}"] .palette-swatch[data-c="{index}"]')
    page.wait_for_timeout(200)


def test_a_name_keeps_its_colour_when_another_line_leaves(new_page, base_url):
    ev = _open(new_page, base_url)
    palette = ev.page.evaluate(PALETTE)
    _run(ev, THREE)
    first = ev.page.evaluate(COLOURS)
    # The first run gives each line the colour of its place, as before.
    assert first == {"business": palette[0], "free": palette[1], "team": palette[2]}
    _run(ev, {"business": 90, "team": 30})
    assert ev.page.evaluate(COLOURS) == {"business": palette[0], "team": palette[2]}
    # A new name does not take the colour free is waiting to have back.
    _run(ev, {"business": 90, "team": 30, "pro": 70})
    assert ev.page.evaluate(COLOURS)["pro"] == palette[3]
    _run(ev, {**THREE, "pro": 70})
    assert ev.page.evaluate(COLOURS)["free"] == palette[1]
    assert ev.errors == []


def test_other_stays_grey_and_null_gets_a_colour(new_page, base_url):
    ev = _open(new_page, base_url)
    ev.run = {**_answer({"free": 60}), "rows": _answer({"free": 60, "(other)": 50})["rows"]
              + [{"bucket": d, "value": 5, "incomplete": False, "plan": None} for d in DAYS[-3:]]}
    ev.run_query()
    ev.page.wait_for_timeout(500)
    got = ev.page.evaluate(COLOURS)
    assert got["(other)"].upper() == "#8A8178"
    kept = ev.page.evaluate("() => seriesColors")
    assert "(other)" not in kept and "(null)" in kept and "free" in kept
    _open_menu(ev.page)
    assert ev.page.eval_on_selector_all("#line-colour-list li", "(ls) => ls.map((l) => l.dataset.name)") == ["free", "(null)"]
    assert ev.errors == []


def test_a_pick_survives_a_reload_and_back_to_automatic_restores_it(new_page, base_url):
    ev = _open(new_page, base_url)
    palette = ev.page.evaluate(PALETTE)
    _run(ev, THREE)
    _pick(ev.page, "team", 7)
    assert ev.page.evaluate(COLOURS)["team"] == palette[7]
    assert ev.page.inner_text('#line-colour-list li[data-name="team"] .line-how') == "picked"
    assert ev.page.is_visible("#format-pop .format-body"), "the menu closed under the pick"
    ev.page.wait_for_timeout(900)
    assert load()["chart_series_colors"]["team"]["c"] == 7
    ev.page.reload()
    ev.page.wait_for_load_state("load")
    _run(ev, THREE)
    assert ev.page.evaluate(COLOURS)["team"] == palette[7]
    _open_menu(ev.page)
    ev.page.click('#line-colour-list li[data-name="team"] button.line-colour')
    ev.page.click('#line-colour-list li[data-name="team"] .palette-auto')
    ev.page.wait_for_timeout(200)
    assert ev.page.evaluate(COLOURS)["team"] == palette[2]
    assert ev.page.inner_text('#line-colour-list li[data-name="team"] .line-how') == "automatic"
    assert ev.errors == []


def test_a_pick_moves_the_automatic_line_that_had_its_colour(new_page, base_url):
    ev = _open(new_page, base_url)
    palette = ev.page.evaluate(PALETTE)
    _run(ev, THREE)
    _pick(ev.page, "team", 0)
    got = ev.page.evaluate(COLOURS)
    assert got["team"] == palette[0]
    assert got["business"] not in (palette[0], palette[1], palette[2]), got
    assert len(set(got.values())) == 3
    assert ev.errors == []


def test_an_order_change_moves_no_colour(new_page, base_url):
    ev = _open(new_page, base_url)
    _run(ev, THREE)
    first = ev.page.evaluate(COLOURS)
    for order in ("smallest", "az", "za"):
        _open_menu(ev.page)
        ev.page.select_option("#chart_legend_order", order)
        ev.page.wait_for_timeout(150)
        assert ev.page.evaluate(COLOURS) == first, order
    assert ev.errors == []


def test_the_map_keeps_forty_names_and_every_pick(new_page, base_url):
    old = {f"gone-{i:02d}": {"c": i % 20, "seen": f"2026-01-{i % 28 + 1:02d}T00:00:00Z"} for i in range(45)}
    old["gone-00"] = {"c": 5, "picked": True, "auto": 0, "seen": "2000-01-01T00:00:00Z"}
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_series_colors": old})
    _run(ev, THREE)
    kept = ev.page.evaluate("() => seriesColors")
    assert len(kept) == 40, len(kept)
    assert kept["gone-00"]["picked"] is True
    assert {"business", "free", "team"} <= set(kept)
    assert ev.errors == []


def test_a_bad_stored_map_is_read_as_empty(new_page, base_url):
    ev = _open(new_page, base_url, mapping={**MAPPING, "chart_series_colors": {"team": {"c": 99}, "free": "x"}})
    _run(ev, THREE)
    assert set(ev.page.evaluate("() => seriesColors")) == {"business", "free", "team"}
    assert ev.errors == []


def test_a_run_alone_leaves_a_saved_report_saved(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    page.wait_for_timeout(900)
    page.click("#report-save")
    page.wait_for_function("document.getElementById('report-state').textContent.startsWith('Saved ')")
    _run(ev, THREE)
    page.wait_for_timeout(1200)
    assert page.inner_text("#report-state").startswith("Saved "), page.inner_text("#report-state")
    assert set(load()["chart_series_colors"]) == {"business", "free", "team"}
    _pick(page, "free", 9)
    page.wait_for_function("document.getElementById('report-state').textContent === 'Unsaved changes'")
    page.click("#report-save")
    page.wait_for_function("document.getElementById('report-state').textContent.startsWith('Saved ')")
    saved = json.loads(reports.reports_path().read_text(encoding="utf-8"))["reports"][0]["form"]
    assert (saved["chart_series_colors"]["free"]["c"], saved["chart_series_colors"]["free"]["picked"]) == (9, True)
    assert ev.errors == []
