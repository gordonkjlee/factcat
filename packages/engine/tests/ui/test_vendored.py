"""The browser tests stay off the network: what the templates load from a CDN is vendored.

Runs in the default suite (no browser). Mutations that must fail: a template
script URL that is not in VENDORED; a vendored file whose bytes differ from the
CDN's; a ui test that opens a browser outside the shared `new_page` fixture.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .conftest import CHART_JS, VENDORED

TEMPLATES = Path(__file__).parents[2] / "factcat_app" / "templates"
UI_TESTS = Path(__file__).parent

# sha256 of the CDN response for CHART_JS: jsDelivr's six-line comment over the
# npm tarball's dist/chart.umd.js (74401d73...8fd8f3), whose MIT header is intact.
CHART_JS_SHA256 = "d2af8974e95271638772e9e9524db5b9a6f58d6ec2d5d781400447b4a31c681e"

EXTERNAL_LOAD = re.compile(r"<(?:script|link|img)\b[^>]*\b(?:src|href)=\"(https?://[^\"]+)\"")


def test_vendored_chart_js_is_the_pinned_cdn_file():
    assert hashlib.sha256(VENDORED[CHART_JS].read_bytes()).hexdigest() == CHART_JS_SHA256


def test_every_external_resource_a_template_loads_is_vendored():
    loaded = {url for page in TEMPLATES.glob("*.html") for url in EXTERNAL_LOAD.findall(page.read_text("utf-8"))}
    assert CHART_JS in loaded
    assert loaded <= VENDORED.keys(), sorted(loaded - VENDORED.keys())


def test_ui_tests_open_pages_only_through_the_shared_fixture():
    offenders = [
        p.name
        for p in UI_TESTS.glob("test_*.py")
        if p.name != Path(__file__).name and re.search(r"sync_playwright|\.new_page\(|\.new_context\(", p.read_text("utf-8"))
    ]
    assert offenders == []
