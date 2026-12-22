"""Main-flow screenshots for the ui-ux-review gate. Warehouse is mocked.

Run: python -m pytest -m ui tests/ui (needs `pip install playwright` and
`python -m playwright install chromium`). PNGs land in test-results/ui/.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

OUT = Path("test-results/ui")
SCREENS = {
    "setup": "/setup", "events": "/events", "funnel": "/funnel", "retention": "/retention",
    "reports": "/reports",
}
WIDTHS = (390, 1440)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("name", SCREENS)
def test_screen(new_page, base_url, name, width, scheme):
    OUT.mkdir(parents=True, exist_ok=True)
    # The app's theme is the Preferences choice, not the browser's colour scheme.
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": scheme}), encoding="utf-8")
    page = new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base_url + SCREENS[name])
    page.wait_for_load_state("load")
    page.wait_for_timeout(500)
    assert page.evaluate("document.documentElement.dataset.theme") == scheme
    overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
    page.screenshot(path=str(OUT / f"{name}-{width}-{scheme}.png"), full_page=True)
    assert errors == [], errors
    assert not overflow, "horizontal overflow"


_CONTRAST = """(sel) => {
  // rgb()/rgba() give 0-255 channels; color-mix() computes to color(srgb ...) with 0-1 channels.
  const rgba = (c) => {
    const v = c.replace(/^color\\(srgb/, "").match(/[\\d.]+/g).map(Number);
    const k = c.startsWith("color(") ? 255 : 1;
    return [v[0] * k, v[1] * k, v[2] * k, v.length > 3 ? v[3] : 1];
  };
  const lum = ([r, g, b]) => [r, g, b].map((v) => {
    v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  // The label sits on its own background (the hover wash) laid over the rail.
  const rail = rgba(getComputedStyle(document.querySelector(".rail")).backgroundColor);
  const item = document.querySelector(sel);
  const own = rgba(getComputedStyle(item).backgroundColor);
  const bg = rail.slice(0, 3).map((c, i) => own[i] * own[3] + c * (1 - own[3]));
  const fg = lum(rgba(getComputedStyle(item).color));
  const back = lum(bg);
  return (Math.max(fg, back) + 0.05) / (Math.min(fg, back) + 0.05);
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_setup_entry_reads_on_the_rail_before_a_mapping(new_page, base_url, scheme):
    """The rail is dark in both themes. Mutation: colour the entry with the
    theme's snow again and the dark case drops to about 1:1; a light hover wash fails it too."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": scheme}), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 900})
    page.goto(base_url + "/events")
    assert page.locator(".rail-setup.needs-mapping").count() == 1
    assert page.evaluate(_CONTRAST, ".rail-setup") >= 4.5
    assert page.evaluate(_CONTRAST, ".rail") >= 4.5  # what a bare node on the rail inherits
    page.hover(".rail-item[href='/funnel']")
    page.wait_for_timeout(200)
    hovered = page.evaluate(_CONTRAST, ".rail-item[href='/funnel']")
    print(f"{scheme}: setup {page.evaluate(_CONTRAST, '.rail-setup'):.2f}, hovered {hovered:.2f}")
    assert hovered >= 4.5


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_setup_entry_keeps_ink_on_ochre_while_open(new_page, base_url, scheme):
    """Mutation: drop :not(.active) and the open Setup entry turns pale on ochre."""
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": scheme}), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 900})
    page.goto(base_url + "/setup")
    assert page.locator(".rail-setup.active.needs-mapping").count() == 1
    assert page.evaluate("getComputedStyle(document.querySelector('.rail-setup')).color") == "rgb(28, 25, 23)"


_CAT_DISC = """(sel) => { const s = getComputedStyle(document.querySelector(sel));
  return {radius: s.borderTopLeftRadius, bg: s.backgroundColor, pad: parseFloat(s.paddingTop)}; }"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("name,sel", [("events", "#waiting-cat"), ("funnel", "#waiting-cat"),
                                      ("retention", "#waiting-cat"), ("reports", "#reports-empty img")])
def test_the_cat_sits_in_a_cream_disc_on_either_theme(new_page, base_url, name, sel, scheme):
    """The art is drawn on cream, so it is shown as a round badge, never a square.

    Mutation: drop the disc rule from mascot.css -> red.
    """
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"theme": scheme}), encoding="utf-8")
    if name == "reports":
        Path(os.environ["FACTCAT_REPORTS"]).unlink(missing_ok=True)
    page = new_page(viewport={"width": 1440, "height": 900})
    page.goto(base_url + SCREENS[name])
    page.wait_for_load_state("load")
    assert page.is_visible(sel)
    seen = page.evaluate(_CAT_DISC, sel)
    assert seen["radius"] == "50%", seen
    assert seen["bg"] == "rgb(238, 232, 205)", seen
    assert seen["pad"] > 0, seen
