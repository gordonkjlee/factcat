"""The estimate chip after a Run that followed a change at once, in a real browser.

Run drops the estimate a change scheduled, so a change followed straight away
by Run used to leave the chip pricing the form before the change. The
estimate is answered by the page's route with bytes that follow the range, so
a chip that kept the old figure reads the old range's bytes.

Mutation that must fail: drop the re-ask after a run in any screen's submit
handler (``if (lastEstimateKey !== estimateKey(payload())) runEstimate();``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from .test_report_layout import MAPPING as REPORT_MAPPING, _funnel_rows, _retention_rows
from .test_volume_pane import MAPPING as EVENTS_MAPPING, _run_answer

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

GIB = 1024 ** 3


class _Fake:
    def __init__(self, kind):
        self.dialect = kind

    def run(self, sql, dry_run=False, **kw):
        rows = _retention_rows() if "cohort" in sql.lower() else _funnel_rows()
        return SimpleNamespace(rows=rows, bytes_processed=1, bytes_billed=1, job_id=None)


@pytest.fixture(autouse=True)
def fake_warehouse(monkeypatch):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _Fake(kind))


def _estimate(route):
    body = json.loads(route.request.post_data or "{}")
    rng = body.get("funnel_range") or body.get("retention_range") or body
    route.fulfill(status=200, content_type="application/json", body=json.dumps(
        {"ok": True, "bytes": int(rng.get("range_n") or 1) * GIB, "cap": None, "over_cap": False}))


@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_a_change_then_run_at_once_still_prices_the_changed_form(new_page, base_url, screen):
    mapping = {**EVENTS_MAPPING, "pane_volume_open": False} if screen == "events" else REPORT_MAPPING
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1000})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/api/event_values", lambda r: r.fulfill(
        status=200, content_type="application/json",
        body=json.dumps({"ok": True, "values": ["signup_completed", "invoice_paid"]})))
    if screen == "events":
        page.route("**/api/run", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps(_run_answer())))
    page.route("**/api/estimate" if screen == "events" else f"**/api/{screen}/estimate", _estimate)
    page.goto(f"{base_url}/{screen}")
    page.wait_for_load_state("networkidle")
    page.wait_for_function("() => /GB/.test(document.getElementById('run-estimate').textContent)")
    assert not page.inner_text("#run-estimate").startswith("~90\u00a0GB")

    page.select_option("#range_choice", "last:90:day")
    page.click("#run")
    page.wait_for_function("document.getElementById('run').textContent === 'Run'")
    page.wait_for_timeout(900)
    assert page.inner_text("#run-estimate").startswith("~90\u00a0GB")
    assert errors == []
