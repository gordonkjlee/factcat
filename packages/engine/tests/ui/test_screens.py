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
