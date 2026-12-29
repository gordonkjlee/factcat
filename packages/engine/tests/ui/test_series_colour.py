"""A line keeps its colour by name on this report, and a colour can be picked.

/api/run is answered by hand, so what is asserted is the page and what it keeps
in the working copy and the saved report.

Mutations that must fail:
- colour by place again (``lineColor`` ignores the map) -> test_a_name_keeps_its_colour_when_another_line_leaves
- a run's own colours mark a saved report changed (picks-only essence dropped) -> test_a_run_alone_leaves_a_saved_report_saved
- a pick leaves the automatic line on its colour -> test_a_pick_moves_the_automatic_line_that_had_its_colour
- the 40-name cap drops a pick -> test_the_map_keeps_forty_names_and_every_pick
- remembered colours never reach the saved report -> test_a_reopened_report_keeps_its_colours
- Escape heard only inside the palette -> test_escape_from_the_row_or_a_colour_closes_the_colours
- colours as loose buttons, not a radio group -> test_the_colours_are_a_radio_group_with_one_tab_stop
- a lower row's colours left below the list's fold -> test_a_lower_rows_colours_open_in_view
- arrows that choose as they move -> test_arrowing_across_colours_moves_no_other_line
- a focus ring wider than the gap between colours less a neighbour's own outward paint (an outline or outer shadow), or the palette's padding -> test_a_focused_colours_ring_clears_its_neighbours
- a focus ring that touches the swatch, or whose inner band is see-through or not the menu's background -> test_the_focus_ring_stands_apart_from_every_colour
- a colour under 24px, or a scrollbar or a narrow window that takes one's room -> test_every_colour_is_a_whole_target_on_screen
- the menu opening past the results column, or a long name pushing it there -> test_every_colour_is_a_whole_target_on_screen
- up and down that step by ten whatever the row holds -> test_up_and_down_follow_the_rows_on_screen
- colours, the current mark, the focus ring or a colour's edge left to forced colours, or a mark in the app's own colours -> test_forced_colours_keep_the_colours_and_their_marks
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from factcat_app import reports
from factcat_app.config import load

from .test_volume_pane import DAYS, MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")
REAL_SCROLLBARS = True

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


def test_a_reopened_report_keeps_its_colours(new_page, base_url):
    """Run, start another report, open this one again: removing a value must still recolour nothing."""
    ev = _open(new_page, base_url)
    page = ev.page
    palette = page.evaluate(PALETTE)
    page.wait_for_timeout(900)
    page.click("#report-name")
    page.fill("#report-name", "Plans")
    page.click("#report-save")
    page.wait_for_function("document.getElementById('report-state').textContent.startsWith('Saved ')")
    _run(ev, THREE)
    assert ev.page.evaluate(COLOURS)["team"] == palette[2]
    page.wait_for_timeout(1200)
    assert page.inner_text("#report-state").startswith("Saved ")
    page.click("#report-menu-btn")
    page.click('#report-menu [data-action="new"]')
    page.wait_for_load_state("load")
    page.wait_for_timeout(600)
    page.goto(base_url + "/reports")
    page.wait_for_load_state("load")
    page.click('#reports-list tbody tr[data-name="Plans"] .report-open')
    page.wait_for_url(base_url + "/events")
    page.wait_for_load_state("load")
    page.wait_for_timeout(600)
    _run(ev, {"business": 90, "team": 30})
    assert ev.page.evaluate(COLOURS) == {"business": palette[0], "team": palette[2]}
    assert ev.errors == []


def _open_colours(page, name):
    _open_menu(page)
    page.click(f'#line-colour-list li[data-name="{name}"] button.line-colour')


def test_escape_from_the_row_or_a_colour_closes_the_colours(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    _run(ev, THREE)
    row = '#line-colour-list li[data-name="free"]'
    for start in ("button.line-colour", '.palette-swatch[aria-checked="true"]'):
        _open_colours(page, "free")
        assert page.is_visible(f"{row} .palette")
        page.focus(f"{row} {start}")
        page.keyboard.press("Escape")
        assert page.is_hidden(f"{row} .palette"), start
        assert page.evaluate("document.activeElement.matches('#line-colour-list li[data-name=\"free\"] button.line-colour')"), start
        assert page.get_attribute(f"{row} button.line-colour", "aria-expanded") == "false"
        assert page.evaluate("document.getElementById('format-pop').open"), start
    assert ev.errors == []


def test_the_colours_are_a_radio_group_with_one_tab_stop(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    palette = page.evaluate(PALETTE)
    _run(ev, THREE)
    _open_colours(page, "team")
    row = '#line-colour-list li[data-name="team"]'
    btn = page.locator(f"{row} button.line-colour")
    group = page.locator(f"{row} [role=radiogroup]")
    assert btn.get_attribute("aria-controls") == page.locator(f"{row} .palette").get_attribute("id")
    assert group.get_attribute("aria-label") == "Colours for team"
    radios = group.locator("[role=radio]")
    assert radios.count() == 20
    assert radios.nth(2).get_attribute("aria-label") == "pink"
    assert radios.nth(2).get_attribute("aria-checked") == "true"
    assert page.evaluate(f"[...document.querySelectorAll('{row} [role=radio]')].filter((b) => b.tabIndex === 0).length") == 1
    # Tab from the row lands on the current colour; arrows move along, and Enter or Space chooses.
    btn.focus()
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "pink"
    page.keyboard.press("ArrowRight")
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "green"
    assert radios.nth(3).get_attribute("tabindex") == "0" and radios.nth(2).get_attribute("tabindex") == "-1"
    assert page.evaluate(COLOURS)["team"] == palette[2]
    page.keyboard.press("Enter")
    assert page.evaluate(COLOURS)["team"] == palette[3]
    assert radios.nth(3).get_attribute("aria-checked") == "true"
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Space")
    assert page.evaluate(COLOURS)["team"] == palette[13]
    assert ev.errors == []


def test_a_lower_rows_colours_open_in_view(new_page, base_url):
    ev = _open(new_page, base_url)
    page = ev.page
    plans = {f"plan_{i:02d}": 100 - i for i in range(10)}
    _run(ev, plans)
    _open_colours(page, "plan_09")
    got = page.evaluate("""() => { const list = document.getElementById('line-colour-list');
      const pal = document.querySelector('#line-colour-list li[data-name="plan_09"] .palette');
      const l = list.getBoundingClientRect(), p = pal.getBoundingClientRect();
      return {top: list.scrollTop, height: list.scrollHeight, view: list.clientHeight, inside: p.top >= l.top - 0.5 && p.bottom <= l.bottom + 0.5}; }""")
    assert got["height"] > got["view"] and got["top"] > 0, got
    assert got["inside"], got
    assert page.inner_text("#desc-line-colours") == "Each line keeps its colour on every run of this report."
    assert ev.errors == []


def test_arrowing_across_colours_moves_no_other_line(new_page, base_url):
    """Passing over colours other lines hold must not take them; only Enter or Space chooses."""
    ev = _open(new_page, base_url)
    page = ev.page
    _run(ev, {f"plan_{i:02d}": 100 - i for i in range(10)})
    before = page.evaluate(COLOURS)
    _open_colours(page, "plan_00")
    page.focus('#line-colour-list li[data-name="plan_00"] .palette-swatch[aria-checked="true"]')
    for _ in range(3):
        page.keyboard.press("ArrowRight")
    assert page.evaluate("document.activeElement.dataset.c") == "3"
    assert page.evaluate(COLOURS) == before
    assert page.evaluate("() => Object.values(seriesColors).some((e) => e.picked)") is False
    assert ev.errors == []


_RING = r"""() => {
  const reach = (el) => {
    const cs = getComputedStyle(el);
    let out = cs.outlineStyle === "none" ? 0 : parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
    for (const m of cs.boxShadow.matchAll(/rgba?\([^)]*\)\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+([\d.]+)px\s+(-?[\d.]+)px(\s+inset)?/g)) {
      if (!m[5]) out = Math.max(out, Math.max(Math.abs(+m[1]), Math.abs(+m[2])) + +m[3] + +m[4]);
    }
    return out;
  };
  const grow = (el) => {
    const r = el.getBoundingClientRect(), d = reach(el);
    return {left: r.left - d, right: r.right + d, top: r.top - d, bottom: r.bottom + d};
  };
  const el = document.activeElement, ring = reach(el), out = grow(el);
  // A neighbour's own outward paint (an outline or outer shadow) counts as much as its box.
  const hits = [...el.parentElement.children].filter((b) => b !== el).filter((b) => {
    const n = grow(b);
    return n.left < out.right && n.right > out.left && n.top < out.bottom && n.bottom > out.top;
  }).map((b) => b.dataset.c);
  const clip = document.getElementById("line-colour-list").getBoundingClientRect();
  const clipped = out.left < clip.left || out.right > clip.right || out.top < clip.top || out.bottom > clip.bottom;
  return {c: el.dataset.c, checked: el.getAttribute("aria-checked"), ring, hits, clipped};
}"""


def test_a_focused_colours_ring_clears_its_neighbours(new_page, base_url):
    """The ring is drawn under the neighbouring colours and their own markings, so
    one wider than the gap is cut by them; the list scrolls, so it clips one past
    its own edge. Team's current colour is 2: 1, 3 and 12 sit beside it."""
    ev = _open(new_page, base_url)
    page = ev.page
    _run(ev, THREE)
    _open_colours(page, "team")
    page.focus('#line-colour-list li[data-name="team"] .palette-swatch[aria-checked="true"]')
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowRight")
    seen = [page.evaluate(_RING)]
    for key in ("ArrowLeft", "ArrowRight", "ArrowDown", "ArrowUp", "ArrowRight", "Home", "End", "ArrowUp"):
        page.keyboard.press(key)
        seen.append(page.evaluate(_RING))
    assert [s["c"] for s in seen] == ["2", "1", "2", "12", "2", "3", "0", "19", "9"]
    assert seen[0]["checked"] == "true" and seen[0]["ring"] > 0, seen[0]
    for s in seen:
        assert s["ring"] > 0 and not s["hits"] and not s["clipped"], s
    assert ev.errors == []


# What is painted at the focused swatch's edge, and outward from it: an earlier shadow covers a later one.
_BANDS = r"""() => {
  const el = document.activeElement, cs = getComputedStyle(el);
  const rgb = (c) => c.match(/[\d.]+/g).slice(0, 3).map(Number);
  const opaque = (c) => c.startsWith("rgb(");
  let edge = rgb(cs.backgroundColor), inset = false, reach = 0;
  const bands = [];
  for (const m of cs.boxShadow.matchAll(/(rgba?\([^)]*\))\s+(-?[\d.]+)px\s+(-?[\d.]+)px\s+([\d.]+)px\s+(-?[\d.]+)px(\s+inset)?/g)) {
    if (m[6]) { if (!inset) edge = rgb(m[1]); inset = true; }
    else if (+m[5] > reach) { bands.push({colour: rgb(m[1]), width: +m[5] - reach, solid: opaque(m[1]) && !+m[2] && !+m[3] && !+m[4]}); reach = +m[5]; }
  }
  return {c: el.dataset.c, checked: el.getAttribute("aria-checked"), edge, bands,
          menu: rgb(getComputedStyle(el.closest(".format-body")).backgroundColor)};
}"""


def _contrast(a, b):
    def light(rgb):
        r, g, b = ((v / 255) / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((light(a), light(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("name, current", [("business", "0"), ("team", "2")])
def test_the_focus_ring_stands_apart_from_every_colour(new_page, base_url, theme, name, current):
    """The first colour is the ring's own ochre, so a ring touching it reads as a
    bigger square. Business's current colour is that ochre; team's is not."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": theme}), encoding="utf-8")
    ev = _open(new_page, base_url)
    page = ev.page
    assert page.evaluate("() => document.documentElement.dataset.theme") == theme
    _run(ev, THREE)
    _open_colours(page, name)
    page.focus(f'#line-colour-list li[data-name="{name}"] .palette-swatch[aria-checked="true"]')
    page.keyboard.press("Home")
    seen = [page.evaluate(_BANDS)]
    for _ in range(len(page.evaluate(PALETTE)) - 1):
        page.keyboard.press("ArrowRight")
        seen.append(page.evaluate(_BANDS))
    assert [s["c"] for s in seen] == [str(i) for i in range(len(seen))]
    assert [s["c"] for s in seen if s["checked"] == "true"] == [current]
    for s in seen:
        assert len(s["bands"]) >= 2, s
        inner, ring = s["bands"][0], s["bands"][-1]
        # See-through, shifted or blurred, a band lets the ochre behind it touch the colour.
        assert all(b["solid"] for b in s["bands"]) and inner["colour"] == s["menu"], s
        assert inner["width"] >= 2 and ring["width"] >= 2, s
        assert _contrast(ring["colour"], inner["colour"]) >= 3, s
        # The palette's lightest blue is a little over 2:1 on the light menu itself.
        assert _contrast(inner["colour"], s["edge"]) >= 2, s
    assert ev.errors == []


_LONG = "enterprise_plan_with_a_name_that_runs_to_sixty_letters_or_so_emea"
_MANY = {f"plan_{i:02d}": 100 - i for i in range(10)}

_TARGETS = r"""() => {
  const box = (el) => { const r = el.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, w: r.width, h: r.height}; };
  const pal = [...document.querySelectorAll("#line-colour-list .palette")].find((p) => !p.hidden);
  const list = document.getElementById("line-colour-list"), l = box(list), results = document.querySelector(".results");
  const all = [...pal.querySelectorAll(".palette-swatch")];
  const missed = all.filter((b) => {
    const r = b.getBoundingClientRect();
    return ![[r.left + 1, r.top + 12], [r.right - 1, r.top + 12], [r.left + 12, r.top + 1], [r.left + 12, r.bottom - 1]]
      .every(([x, y]) => document.elementFromPoint(x, y) === b);
  }).map((b) => b.dataset.c);
  const r = box(results);
  return {all: all.map(box), missed, menu: box(document.querySelector("#format-pop .format-body")),
          list: {left: l.left, right: l.left + list.clientWidth}, bar: list.offsetWidth - list.clientWidth,
          room: {left: r.left, right: Math.min(r.left + results.clientWidth, document.documentElement.clientWidth)}};
}"""


def _colours_at(new_page, base_url, width, plans, name, height=900):
    ev = _open(new_page, base_url)
    page = ev.page
    _run(ev, plans)
    if width < 600:
        page.click("#config-toggle")
    page.set_viewport_size({"width": width, "height": height})
    _open_colours(page, name)
    # Near the window's bottom: the toolbar is pinned over its top and a folded query panel's tab floats over its middle.
    page.eval_on_selector(f'#line-colour-list li[data-name="{name}"] .palette', "(p) => { p.scrollIntoView({block: 'end'}); document.querySelector('.results').scrollBy(0, 20); }")
    return ev


@pytest.mark.parametrize("width, height, across", [(1440, 900, 10), (960, 900, 10), (860, 900, 10), (800, 900, 10), (720, 450, 7), (390, 900, 8)])
@pytest.mark.parametrize("plans, name", [(THREE, "team"), (_MANY, "plan_09"), ({**_MANY, _LONG: 200}, _LONG)], ids=["three", "scrolls", "long-name"])
def test_every_colour_is_a_whole_target_on_screen(new_page, base_url, width, height, across, plans, name):
    """24 by 24 CSS px is the smallest target WCAG 2.2 allows. 720 by 450 is a 1440 by 900 window at 200% zoom."""
    ev = _colours_at(new_page, base_url, width, plans, name, height)
    got = ev.page.evaluate(_TARGETS)
    assert len(got["all"]) == 20 and got["missed"] == [], got
    assert all(b["w"] >= 24 and b["h"] >= 24 for b in got["all"]), got["all"]
    assert sum(b["top"] == got["all"][0]["top"] for b in got["all"]) == across
    assert (got["bar"] > 0) == (len(plans) > 3), got["bar"]
    assert got["menu"]["left"] >= got["room"]["left"] and got["menu"]["right"] <= got["room"]["right"], got
    # The focus ring reaches 5px past a colour; the list cuts off anything beyond its edge.
    assert all(b["left"] - 5 >= got["list"]["left"] and b["right"] + 5 <= got["list"]["right"] for b in got["all"]), got
    if len(plans) == 3 and width == 1440:
        assert abs(got["menu"]["w"] - 328) <= 1, got["menu"]
    assert ev.errors == []


@pytest.mark.parametrize("width, across", [(1440, 10), (720, 7)])
def test_up_and_down_follow_the_rows_on_screen(new_page, base_url, width, across):
    ev = _colours_at(new_page, base_url, width, THREE, "team")
    page = ev.page
    swatch = '#line-colour-list li[data-name="team"] .palette-swatch'
    where = "() => { const e = document.activeElement; return [e.dataset.c, e.offsetLeft, e.offsetTop]; }"
    assert page.eval_on_selector_all(swatch, "(bs) => bs.filter((b) => b.offsetTop === bs[0].offsetTop).length") == across
    for start in (0, across - 1):
        page.focus(swatch)
        page.keyboard.press("Home")
        for _ in range(start):
            page.keyboard.press("ArrowRight")
        first = page.evaluate(where)
        column = list(range(start, 20, across))
        for key, order in (("ArrowDown", column[1:] + column[:1]), ("ArrowUp", column[::-1])):
            for c in order:
                page.keyboard.press(key)
                at = page.evaluate(where)
                assert (at[0], at[1]) == (str(c), first[1]), (key, at, first)
        assert page.evaluate(where) == first
    assert ev.errors == []


_FORCED = r"""() => {
  const rgb = (c) => c.match(/[\d.]+/g).slice(0, 3).map(Number);
  const system = (name) => {
    const el = document.body.appendChild(document.createElement("i"));
    el.style.cssText = "forced-color-adjust: none; color: " + name;
    const c = rgb(getComputedStyle(el).color);
    el.remove();
    return c;
  };
  const paint = (el) => {
    const cs = getComputedStyle(el), inside = [], outside = [];
    for (const m of cs.boxShadow.matchAll(/(rgba?\([^)]*\))\s+0px\s+0px\s+0px\s+([\d.]+)px(\s+inset)?/g)) (m[3] ? inside : outside).push([rgb(m[1]), +m[2]]);
    const r = el.getBoundingClientRect();
    return {fill: cs.backgroundColor, edge: [rgb(cs.borderTopColor), parseFloat(cs.borderTopWidth)], inside, outside, w: r.width, h: r.height};
  };
  const pal = [...document.querySelectorAll("#line-colour-list .palette")].find((p) => !p.hidden);
  return {
    canvas: system("Canvas"), text: system("CanvasText"), highlight: system("Highlight"),
    palette: SERIES_COLORS.map((hex) => "rgb(" + [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(", ") + ")"),
    menu: rgb(getComputedStyle(pal.closest(".format-body")).backgroundColor),
    colours: [...pal.querySelectorAll(".palette-swatch")].map(paint),
    rows: [...document.querySelectorAll("#line-colour-list .line-colour .swatch")].map(paint),
    at: Number(document.activeElement.dataset.c),
  };
}"""


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("system", ["light", "dark"])
def test_forced_colours_keep_the_colours_and_their_marks(new_page, base_url, system, theme):
    """Windows High Contrast, as Chromium emulates it: the browser repaints backgrounds and drops
    shadows unless an element opts out. The app's own theme must not leak into the marks."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": theme}), encoding="utf-8")
    ev = _open(lambda **o: new_page(forced_colors="active", color_scheme=system, **o), base_url)
    page = ev.page
    assert page.evaluate("() => matchMedia('(forced-colors: active)').matches")
    _run(ev, THREE)
    _open_colours(page, "team")
    page.focus('#line-colour-list li[data-name="team"] .palette-swatch[aria-checked="true"]')
    page.keyboard.press("Home")
    for at in range(20):
        got = page.evaluate(_FORCED)
        canvas, text, highlight = got["canvas"], got["text"], got["highlight"]
        assert got["at"] == at and got["menu"] == canvas and (sum(canvas) < sum(text)) == (system == "dark"), got
        assert [c["fill"] for c in got["colours"]] == got["palette"]
        assert [r["fill"] for r in got["rows"]] == got["palette"][:3]
        assert all(c["edge"] == [text, 1] for c in got["colours"] + got["rows"]), got
        assert all((c["w"], c["h"]) == (24, 24) for c in got["colours"]), got
        assert all(round(r["w"], 1) == round(r["h"], 1) == 12.8 for r in got["rows"]), got
        for i, c in enumerate(got["colours"]):
            # The current colour is marked inside it, focus is a ring outside it, in another colour.
            assert c["inside"] == ([[text, 2], [canvas, 3]] if i == 2 else []), (i, c)
            assert c["outside"] == ([[canvas, 2], [highlight, 5]] if i == at else []), (i, c)
        assert highlight != text and _contrast(highlight, canvas) >= 3 and _contrast(text, canvas) >= 3, got
        ring = page.evaluate(_RING)
        assert ring["ring"] == 5 and not ring["hits"] and not ring["clipped"], ring
        page.keyboard.press("ArrowRight")
    assert ev.errors == []
