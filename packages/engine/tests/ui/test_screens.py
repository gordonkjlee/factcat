"""Main-flow screenshots for the ui-ux-review gate. Warehouse is mocked.

Run: python -m pytest -m ui tests/ui (needs `pip install playwright` and
`python -m playwright install chromium`). PNGs land in test-results/ui/.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.ui
sync_api = pytest.importorskip("playwright.sync_api")

OUT = Path("test-results/ui")
SCREENS = {"setup": "/setup", "events": "/events", "funnel": "/funnel", "retention": "/retention"}
WIDTHS = (390, 1440)


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("name", SCREENS)
def test_screen(base_url, name, width, scheme):
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 900}, color_scheme=scheme)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(base_url + SCREENS[name])
        page.wait_for_load_state("load")
        page.wait_for_timeout(500)
        overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        page.screenshot(path=str(OUT / f"{name}-{width}-{scheme}.png"), full_page=True)
        browser.close()
    assert errors == [], errors
    assert not overflow, "horizontal overflow"
