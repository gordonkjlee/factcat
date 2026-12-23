"""Funnel's caption, from the real run endpoint to the page. The warehouse is a stand-in.

Mutation that must fail: rename the provisional key on either side (the
server's answer or the page's read) -> test_the_caption_says_may_still_convert_as_the_server_decides.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from factcat.warehouses import QueryResult

from .test_filter_row import MAPPING

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")


def _mapping(days_ago: int) -> dict:
    last = (datetime.now(timezone.utc).date() - timedelta(days=days_ago)).isoformat()
    first = (datetime.now(timezone.utc).date() - timedelta(days=days_ago + 6)).isoformat()
    return {
        **MAPPING,
        "funnel_steps": [
            {"mode": "event", "event": "signup_completed", "filters": [], "sql": ""},
            {"mode": "event", "event": "invoice_paid", "filters": [], "sql": ""},
        ],
        "funnel_window_days": 7,
        "funnel_range": {"range_mode": "custom", "custom_kind": "absolute",
                         "start_date": first, "end_date": last},
    }


@pytest.mark.parametrize(
    ("days_ago", "provisional", "ending"),
    [(1, True, "may still convert."), (60, False, "(24-hour days).")],
)
def test_the_caption_says_may_still_convert_as_the_server_decides(
    new_page, base_url, monkeypatch, days_ago, provisional, ending
):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(_mapping(days_ago)), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{base_url}/funnel")
    page.wait_for_load_state("networkidle")
    with page.expect_response("**/api/funnel/run") as answer:
        page.click("#run")
    assert answer.value.json()["provisional"] is provisional
    caption = page.locator("#funnel-caption")
    caption.wait_for(state="visible", timeout=15000)
    text = caption.inner_text().strip()
    assert text.endswith(ending), text
    assert page.evaluate("exportFootnotes()") == [text]
