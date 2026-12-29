"""The report screens in Windows High Contrast, as Chromium emulates it (``forced_colors="active"``).

The browser repaints the page in the system's colours and leaves a canvas alone, so
what is asserted is mostly pixels: the ink a chart drew, against the background the
browser gave the pane under it. Emulation is not a real Windows session.

Mutations that must fail:
- drop base.html's forced-colours tokens, or let the dark theme's outrank them -> test_what_a_chart_draws_can_be_read
- hand a canvas the token as it is written (``cssToken`` without ``paintedHex``) -> test_what_a_chart_draws_can_be_read
- the minor grid painted as the background -> test_every_chart_type_keeps_its_grid_and_its_partial_marks
- no redraw when the setting changes, or the scheme, or on focus -> test_an_open_chart_follows_the_setting
- the export's words in the app theme's colours -> test_an_exported_picture_can_be_read_on_its_own_background
- a chevron left dark, Run without an edge, cohort cells repainted -> test_the_marks_beside_the_charts_show
- Retention's legend keys in the app's slate, or not its lines' colours -> test_retentions_keys_match_their_lines_and_show
- the system's colours given to every element (``html[data-theme]``) -> test_the_page_keeps_the_browsers_own_repaint
- no outline on a type-to-filter list's highlighted row -> test_the_highlighted_row_of_a_list_shows
- no ring on the rail's current screen, or on a pressed button -> test_the_chosen_one_shows
- the ring drawn as the control's own outline, or left over the focus ring -> test_focus_on_the_chosen_one_still_shows
"""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

import pytest

from .combo import field
from .test_report_layout import Screen, fake_warehouse  # noqa: F401 - the fixture is autouse
from .test_volume_pane import MAPPING, _open, _run_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

SCREENS = ("events", "funnel", "retention")
PALETTES = [(system, theme) for system in ("light", "dark") for theme in ("light", "dark")]

_TOOLS = r"""
window.fcSeen = (() => {
  const rgb = (c) => c.match(/[\d.]+/g).slice(0, 3).map(Number);
  const lum = (c) => c.map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (a, b) => {
    const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  const system = (name) => {
    const el = document.body.appendChild(document.createElement("i"));
    el.style.cssText = "forced-color-adjust: none; color: " + name;
    const c = rgb(getComputedStyle(el).color);
    el.remove();
    return c;
  };
  const ground = () => rgb(getComputedStyle(document.querySelector(".pane-chart")).backgroundColor);
  // Every pixel of a box on a chart, laid over the pane's own background.
  const pixels = (c, x, y, w, h) => {
    const r = c.currentDevicePixelRatio, bg = ground();
    const d = c.canvas.getContext("2d").getImageData(Math.round(x * r), Math.round(y * r), Math.max(1, Math.round(w * r)), Math.max(1, Math.round(h * r))).data;
    const out = [];
    for (let i = 0; i < d.length; i += 4) out.push([0, 1, 2].map((k) => bg[k] + (d[i + k] - bg[k]) * d[i + 3] / 255));
    return out;
  };
  // The strongest contrast in a box: what its text or its line reaches.
  const best = (c, x, y, w, h) => Math.max(...pixels(c, x, y, w, h).map((p) => contrast(p, ground())));
  const side = (c, s) => best(c, s.left, s.top, s.width, s.height);
  return {rgb, contrast, system, ground, pixels, best, side};
})();
if (window.Chart) Chart.defaults.animation = false;
"""


def _show(new_page, base_url, screen, theme="light", mapping=None, run=None, **media):
    """A screen with a chart on it, and the page's own errors."""
    prefs = Path(os.environ["FACTCAT_PREFS"])
    make = lambda **o: new_page(**media, **o)  # noqa: E731
    if screen == "events":
        prefs.write_text(json.dumps({"theme": theme}), encoding="utf-8")
        got = _open(make, base_url, mapping={**MAPPING, "chart_labels": True, "chart_legend": "show", **(mapping or {})}, run=run)
        got.page.evaluate(_TOOLS)
        got.run_query()
    else:
        got = Screen(make, base_url, screen)
        prefs.write_text(json.dumps({"theme": theme, "vocab": "plain"}), encoding="utf-8")
        got.open()
        got.page.evaluate(_TOOLS)
        got.run()
    assert got.page.get_attribute("html", "data-theme") == theme
    return got.page, got.errors


_DRAWN = """(screen) => {
  const s = fcSeen, c = chart, out = {"y labels": s.side(c, c.scales.y), "x labels": s.side(c, c.scales.x)};
  if (screen === "events") {
    const v = volumeChart, top = c.getDatasetMeta(0).data[1];
    out.legend = s.side(c, c.legend);
    out["data label"] = s.best(c, top.x - 8, top.y - 18, 16, 10);
    out["volume dates"] = s.side(v, v.scales.x);
    // Past the event's name, which is ink too: its "max" in the quieter ink.
    const row = Object.values(v.scales).find((a) => a.axis === "y");
    out["volume name"] = s.best(v, v.chartArea.left + 14, row.top + 2, 60, 12);
    out["volume tail"] = s.best(v, v.chartArea.left + 125, row.top + 2, 40, 12);
  }
  if (screen === "funnel") {
    const bar = c.getDatasetMeta(0).data[0];
    out["bar label"] = s.best(c, bar.x - 12, bar.y - 18, 24, 12);
  }
  return out;
}"""


@pytest.mark.parametrize("screen", SCREENS)
@pytest.mark.parametrize("system,theme", PALETTES)
def test_what_a_chart_draws_can_be_read(new_page, base_url, system, theme, screen):
    page, errors = _show(new_page, base_url, screen, theme, forced_colors="active", color_scheme=system)
    ground = page.evaluate("() => [fcSeen.ground(), fcSeen.system('Canvas'), fcSeen.system('CanvasText')]")
    assert ground[0] == ground[1] and (sum(ground[1]) < sum(ground[2])) == (system == "dark"), ground
    drawn = page.evaluate(_DRAWN, screen)
    assert all(v >= 7 for v in drawn.values()), drawn
    lines = page.evaluate("() => chart.data.datasets.map((d) => d.borderColor || d.backgroundColor)"
                          ".filter((v) => typeof v === 'string').map((v) => fcSeen.contrast([1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16)), fcSeen.ground()))")
    assert lines and all(v >= 3 for v in lines), lines
    # The tooltip is drawn on the canvas as well.
    tip = page.evaluate("""() => { const t = chart.options.plugins.tooltip;
      const c = (v) => [1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16));
      return [c(t.backgroundColor), c(t.titleColor), c(t.bodyColor)]; }""")
    assert tip == [ground[1], ground[2], ground[2]]
    assert errors == []


@pytest.mark.parametrize("kind", ["line", "area", "bar"])
@pytest.mark.parametrize("system,theme", PALETTES)
def test_every_chart_type_keeps_its_grid_and_its_partial_marks(new_page, base_url, system, theme, kind):
    answer = _run_answer()
    answer["rows"][-1]["value"] = 38  # nearly level, so a gap between dashes is a gap across
    page, errors = _show(new_page, base_url, "events", theme, mapping={"chart_type": kind, "chart_grid": "minor"}, run=answer,
                         forced_colors="active", color_scheme=system)
    assert all(v >= 7 for v in page.evaluate(_DRAWN, "events").values())
    got = page.evaluate("""() => {
      const s = fcSeen, c = chart, y = c.scales.y, area = c.chartArea;
      // Left of the first bar, and of the first point's label, only the grid is drawn.
      const grid = y.ticks.map((t, i) => s.best(c, area.left + (c.config.type === "bar" ? 4 : 14), y.getPixelForTick(i) - 1, 3, 2));
      const v = volumeChart, bars = v.getDatasetMeta(0).data, last = bars[bars.length - 1];
      const hatch = s.pixels(v, last.x - 5, last.y + 1, 10, last.base - last.y - 2).map((p) => s.contrast(p, s.ground()));
      const pts = c.getDatasetMeta(0).data, n = pts.length;
      // Where the line is, column by column between two points; the grid is grey, so only the line has a hue.
      const segment = (i) => { const [a, b] = [pts[i], pts[i + 1]], top = Math.min(a.y, b.y) - 3, out = [];
        for (let k = 0.25; k < 0.75; k += 0.02) out.push(s.pixels(c, a.x + (b.x - a.x) * k, top, 1, Math.abs(a.y - b.y) + 6).some((p) => p[0] - p[2] > 60));
        return out; };
      return {grid, hatch: [Math.min(...hatch), Math.max(...hatch)], solid: segment(n - 3), dashed: segment(n - 2)};
    }""")
    major, minor = got["grid"][0::2], got["grid"][1::2]
    assert minor and all(v >= 3 for v in major) and all(1.2 <= v < 3 for v in minor), got
    # Partial periods are told apart by a dash and a hatch, not by a colour.
    assert got["hatch"][0] < 1.6 and got["hatch"][1] >= 2.5, got
    if kind == "line":
        assert all(got["solid"]) and any(got["dashed"]) and not all(got["dashed"]), got
    assert errors == []


@pytest.mark.parametrize("system,theme", PALETTES)
def test_the_funnels_dropped_bar_stays_striped(new_page, base_url, system, theme):
    page, errors = _show(new_page, base_url, "funnel", theme, forced_colors="active", color_scheme=system)
    base, stripe = page.evaluate("""() => {
      const bar = chart.getDatasetMeta(1).data[1], s = fcSeen;
      const seen = s.pixels(chart, bar.x - 12, (bar.y + bar.base) / 2 - 12, 24, 24).map((p) => s.contrast(p, s.ground()));
      return [Math.min(...seen), Math.max(...seen)];
    }""")
    assert 1.2 <= base < 2.5 and stripe >= 3, (base, stripe)
    assert errors == []


@pytest.mark.parametrize("screen", SCREENS)
def test_an_open_chart_follows_the_setting(new_page, base_url, screen):
    """Each change is one a person makes in Windows with the page open; nothing is run again."""
    page, errors = _show(new_page, base_url, screen, color_scheme="light")
    picture = "() => [chart, screenVolume()].filter(Boolean).map((c) => c.canvas.toDataURL())"
    page.evaluate("() => { window.screenVolume = () => (typeof volumeChart === 'undefined' ? null : volumeChart); }")
    before = page.evaluate(picture)
    for media in ({"forced_colors": "active"}, {"color_scheme": "dark"}, {"color_scheme": "light"}):
        page.emulate_media(**media)
        page.wait_for_timeout(200)
        drawn = page.evaluate(_DRAWN, screen)
        assert all(v >= 7 for v in drawn.values()), (media, drawn)
        assert page.evaluate(picture) != before
    page.emulate_media(forced_colors="none")
    page.wait_for_timeout(200)
    assert page.evaluate(picture) == before
    assert errors == []


def test_one_contrast_theme_to_another_is_seen_on_return(new_page, base_url):
    """No media event says so; the window getting focus back does. An unchanged palette redraws nothing."""
    page, errors = _show(new_page, base_url, "events", forced_colors="active", color_scheme="dark")
    page.evaluate("() => { window.was = chart; window.dispatchEvent(new Event('focus')); }")
    assert page.evaluate("() => chart === was")
    page.evaluate("""() => { chart.canvas.style.setProperty("--fc-ink", "#FFFF00");
      window.dispatchEvent(new Event("focus")); }""")
    assert page.evaluate("() => [chart !== was, chart.options.scales.y.ticks.color]") == [True, "#FFFF00"]
    assert errors == []


@pytest.mark.parametrize("screen", SCREENS)
@pytest.mark.parametrize("system,theme", PALETTES)
def test_an_exported_picture_can_be_read_on_its_own_background(new_page, base_url, system, theme, screen):
    page, errors = _show(new_page, base_url, screen, theme, forced_colors="active", color_scheme=system)
    got = page.evaluate("""() => {
      const off = chartExportCanvas(1, false), g = off.getContext("2d"), s = fcSeen;
      const px = (x, y, w, h) => { const d = g.getImageData(x, y, w, h).data, out = [];
        for (let i = 0; i < d.length; i += 4) out.push([d[i], d[i + 1], d[i + 2]]);
        return out; };
      const ground = px(1, 1, 1, 1)[0], best = (...box) => Math.max(...px(...box).map((p) => s.contrast(p, ground)));
      const axis = chart.scales.y, below = off.height - chart.canvas.clientHeight;
      return {opaque: g.getImageData(1, 1, 1, 1).data[3], title: best(16, 16, 200, 16),
              foot: exportFootnotes().length ? best(16, off.height - 32, 300, 14) : null,
              "y labels": best(Math.round(axis.left), Math.round(below / 2), Math.round(axis.width), off.height - below)};
    }""")
    assert got.pop("opaque") == 255
    assert got["foot"] is not None or screen != "retention"
    assert all(v >= 7 for v in got.values() if v is not None), got
    assert errors == []


@pytest.mark.parametrize("system,theme", PALETTES)
def test_retentions_keys_match_their_lines_and_show(new_page, base_url, system, theme):
    """Also against the backgrounds of Windows' Dusk and Desert themes, which emulation cannot paint."""
    page, errors = _show(new_page, base_url, "retention", theme, forced_colors="active", color_scheme=system)
    page.locator("#heatmap tbody tr:not(.avg)").nth(1).click()
    keys, lines, shown = page.evaluate(r"""(theme) => {
      const s = fcSeen, hex = (v) => [1, 3, 5].map((i) => parseInt(v.slice(i, i + 2), 16));
      const keys = [...document.querySelectorAll(".curve-legend i")].map((el) => s.rgb(getComputedStyle(el).backgroundColor));
      return [keys, chart.data.datasets.map((d) => hex(d.borderColor)),
              keys.flatMap((k) => [s.ground(), hex(theme)].map((g) => s.contrast(k, g)))];
    }""", "#2D3236" if system == "dark" else "#FFFAEF")
    assert keys == lines and keys[0] != keys[1], (keys, lines)
    assert all(v >= 3 for v in shown), shown
    assert errors == []


@pytest.mark.parametrize("screen", SCREENS)
@pytest.mark.parametrize("system,theme", PALETTES)
def test_the_page_keeps_the_browsers_own_repaint(new_page, base_url, system, theme, screen):
    """The browser keeps a system colour the page wrote, and paints its own box behind words: text on it is lost."""
    page, errors = _show(new_page, base_url, screen, theme, forced_colors="active", color_scheme=system)
    wrong = page.evaluate(r"""() => {
      const s = fcSeen, canvas = s.system("Canvas"), out = [];
      document.querySelectorAll("body *").forEach((el) => {
        const cs = getComputedStyle(el);
        if (cs.forcedColorAdjust === "none" || !el.getClientRects().length || el.closest("svg, img, canvas")) return;
        const says = [...el.childNodes].some((n) => n.nodeType === Node.TEXT_NODE && n.textContent.trim());
        if (says && s.contrast(s.rgb(cs.color), canvas) < 4.5) out.push(["text", el.tagName, el.id, el.className]);
        const fill = cs.backgroundColor.match(/[\d.]+/g).map(Number);
        if (el.matches("button") && fill[3] !== 0 && s.contrast(fill, canvas) > 1.6) out.push(["fill", el.tagName, el.id, el.className]);
      });
      return out;
    }""")
    assert wrong == []
    assert errors == []


@pytest.mark.parametrize("system,theme", PALETTES)
def test_the_marks_beside_the_charts_show(new_page, base_url, system, theme):
    page, errors = _show(new_page, base_url, "retention", theme, forced_colors="active", color_scheme=system)
    page.locator("#heatmap tbody tr:not(.avg)").nth(1).click()
    got = page.evaluate(r"""() => {
      const s = fcSeen, ground = s.ground(), css = (q) => getComputedStyle(document.querySelector(q));
      const paint = (c) => { const g = document.createElement("canvas").getContext("2d");
        g.fillStyle = c; g.fillRect(0, 0, 1, 1); return [...g.getImageData(0, 0, 1, 1).data].slice(0, 3); };
      const run = css("#run");
      const cells = [...document.querySelectorAll("#heatmap tbody td[style]")].map((td) => {
        const cs = getComputedStyle(td), bg = paint(cs.backgroundColor);
        return {pct: parseFloat(td.textContent), shade: s.contrast(bg, ground), text: s.contrast(paint(cs.color), bg)};
      });
      const prog = css("#heatmap td.prog");
      return {chevron: s.contrast(s.rgb(css(".fc-combo-chev").color), ground),
              edge: [parseFloat(run.borderTopWidth), s.contrast(s.rgb(run.borderTopColor), ground)], cells,
              progress: [prog.backgroundImage, prog.outlineStyle, s.contrast(paint(prog.color), ground)],
              bar: css("#heatmap tr.on td.l").boxShadow,
              others: css("#heatmap tbody tr:not(.on):not(.avg) td.l").boxShadow};
    }""")
    assert got["chevron"] >= 7, got["chevron"]
    assert got["edge"][0] >= 1 and got["edge"][1] >= 3, got["edge"]
    cells = sorted(got["cells"], key=lambda c: c["pct"])
    assert all(c["text"] >= 4.5 for c in cells), cells
    assert cells[-1]["pct"] == 100 and cells[-1]["shade"] > cells[0]["shade"] + 0.5 > 1.5, cells
    assert "gradient" in got["progress"][0] and got["progress"][1] == "dashed" and got["progress"][2] >= 7, got["progress"]
    assert got["others"] == "none"
    bar = [int(v) for v in got["bar"][got["bar"].index("(") + 1:got["bar"].index(")")].split(",")[:3]]
    assert "3px 0px 0px 0px inset" in got["bar"] and bar == page.evaluate("() => fcSeen.system('CanvasText')"), got["bar"]
    assert errors == []


# Which of the eight pixels in from each edge of a box, at its middle, stand out from the page's background.
_SIDES = r"""async (shot) => {
  const img = new Image();
  img.src = "data:image/png;base64," + shot;
  await img.decode();
  const c = Object.assign(document.createElement("canvas"), {width: img.width, height: img.height}), g = c.getContext("2d");
  g.drawImage(img, 0, 0);
  const s = fcSeen, ground = s.system("Canvas"), w = img.width, h = img.height, mx = w >> 1, my = h >> 1;
  const seen = (x, y) => s.contrast([...g.getImageData(x, y, 1, 1).data].slice(0, 3), ground) >= 3;
  const side = (at) => [0, 1, 2, 3, 4, 5, 6, 7].map((n) => (seen(...at(n)) ? "#" : ".")).join("");
  return [side((n) => [mx, n]), side((n) => [w - 1 - n, my]), side((n) => [mx, h - 1 - n]), side((n) => [n, my])];
}"""


def _sides(page, box):
    """Each side (top, right, bottom, left) of ``box`` as painted, read inwards: ``##......`` is a 2px edge."""
    x, y = round(box["x"]), round(box["y"])
    clip = {"x": x, "y": y, "width": round(box["x"] + box["width"]) - x, "height": round(box["y"] + box["height"]) - y}
    return page.evaluate(_SIDES, base64.b64encode(page.screenshot(clip=clip)).decode())


def _depths(page, box):
    """How deep the mark at each side of ``box`` is, in pixels."""
    return [len(side) - len(side.lstrip("#")) for side in _sides(page, box)]


def _plain_page(new_page, base_url, path, theme, system):
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": theme, "vocab": "plain"}), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1400}, forced_colors="active", color_scheme=system)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base_url + path)
    page.wait_for_load_state("networkidle")
    page.evaluate(_TOOLS)
    return page, errors


LISTS = {
    "events": ".event-card .event-card-name",
    "funnel": ".step:first-child .step-event",
    "retention": "#card-start .card-pick",
    "preferences": "#reporting_timezone",
}


@pytest.mark.parametrize("screen", LISTS)
@pytest.mark.parametrize("system,theme", PALETTES)
def test_the_highlighted_row_of_a_list_shows(new_page, base_url, system, theme, screen):
    if screen == "preferences":
        page, errors = _plain_page(new_page, base_url, "/preferences", theme, system)
    else:
        page, errors = _show(new_page, base_url, screen, theme, forced_colors="active", color_scheme=system)
    field(page, LISTS[screen]).click()
    for key in ("Home", "ArrowDown", "ArrowUp"):  # as it opens, then each way a key moves it
        page.keyboard.press(key)
        rows = page.locator(f"{LISTS[screen]} + .fc-combo.open [role=option]")
        marked = [i for i in range(rows.count()) if "active" in (rows.nth(i).get_attribute("class") or "").split()]
        assert len(marked) == 1 and rows.count() > 1
        other = marked[0] - 1 if marked[0] else marked[0] + 1
        assert min(_depths(page, rows.nth(marked[0]).bounding_box())) >= 2, (key, marked)
        assert min(_depths(page, rows.nth(other).bounding_box())) == 0, (key, other)
    assert errors == []


CHOSEN = {
    "rail, a report": ("/events", '.rail-item[href="/events"]', '.rail-item[href="/funnel"]'),
    "rail, settings": ("/preferences", '.rail-item[href="/preferences"]', '.rail-item[href="/setup"]'),
    "retention, first half": ("/retention", "#mode-on", "#mode-after"),
    "retention, second half": ("/retention", "#mode-after", "#mode-on"),
    "wording": ("/preferences", '[data-vocab="plain"].vocab-card', '[data-vocab="sql"].vocab-card'),
    "clock": ("/preferences", '.hour-clock-btn[data-clock="24"]', '.hour-clock-btn[data-clock="12"]'),
}


def _chosen(new_page, base_url, what, theme, system):
    path, chosen, other = CHOSEN[what]
    page, errors = _plain_page(new_page, base_url, path, theme, system)
    if what == "retention, second half":
        page.click(chosen)
        page.mouse.move(700, 5)
        page.evaluate("() => document.activeElement.blur()")
    page.locator(chosen).scroll_into_view_if_needed()
    return page, errors, page.locator(chosen), page.locator(other)


@pytest.mark.parametrize("what", CHOSEN)
@pytest.mark.parametrize("system,theme", PALETTES)
def test_the_chosen_one_shows(new_page, base_url, system, theme, what):
    page, errors, chosen, other = _chosen(new_page, base_url, what, theme, system)
    on, off = (_depths(page, el.bounding_box()) for el in (chosen, other))
    # At least two pixels more on every side; the second half's own divider may add one to the other.
    assert min(on) >= 2 and min(on) >= min(off) + 2, (on, off)
    assert max(off) <= 1, off
    assert errors == []


@pytest.mark.parametrize("what", ["rail, a report", "retention, first half", "wording", "clock"])
@pytest.mark.parametrize("system", ["light", "dark"])
def test_focus_on_the_chosen_one_still_shows(new_page, base_url, system, what):
    """The browser's focus ring keeps the edge; a gap; then the ring that says chosen."""
    page, errors, chosen, _other = _chosen(new_page, base_url, what, "light", system)
    rest = _sides(page, chosen.bounding_box())
    page.keyboard.press("Tab")
    chosen.focus()
    got = chosen.evaluate("(el) => [el.matches(':focus-visible'), getComputedStyle(el).outlineStyle]")
    assert got == [True, "auto"], got
    focused = _sides(page, chosen.bounding_box())
    assert all(side.startswith("##") and "#.#" not in side for side in rest), rest
    assert all(re.match(r"#{0,2}\.{2,}##\.", side) for side in focused), focused
    assert errors == []
