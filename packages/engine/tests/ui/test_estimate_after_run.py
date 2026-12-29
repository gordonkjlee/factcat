"""The estimate chip after a Run that followed a change at once, in a real browser.

Run drops the estimate a change scheduled, so a change followed straight away
by Run used to leave the chip pricing the form before the change. The
estimate is answered by the page's route with bytes that follow the range, so
a chip that kept the old figure reads the old range's bytes.

Mutations that must fail: drop the re-ask after a run in any screen's submit
handler (``test_a_change_then_run_at_once_still_prices_the_changed_form``);
drop its cap-refusal check (``!(capBlock && capBlock.key === key)``)
(``test_a_run_the_cap_refused_stays_blocked``); show ``#cap-override`` while
``estimatePending`` in any screen's ``syncCostGate``
(``test_run_over_the_limit_waits_for_a_figure_over_it``).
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


def _open(new_page, base_url, screen, under_cap=False):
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
    page.route(_estimate_url(screen), _under_cap if under_cap else _estimate)
    page.goto(f"{base_url}/{screen}")
    page.wait_for_load_state("networkidle")
    page.wait_for_function("() => /GB/.test(document.getElementById('run-estimate').textContent)")
    return page, errors


def _estimate_url(screen):
    return "**/api/estimate" if screen == "events" else f"**/api/{screen}/estimate"


def _run_url(screen):
    return "**/api/run" if screen == "events" else f"**/api/{screen}/run"


def _under_cap(route):
    route.fulfill(status=200, content_type="application/json", body=json.dumps(
        {"ok": True, "bytes": GIB, "cap": 10 * GIB, "over_cap": False}))


@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_a_change_then_run_at_once_still_prices_the_changed_form(new_page, base_url, screen):
    page, errors = _open(new_page, base_url, screen)
    assert not page.inner_text("#run-estimate").startswith("~90\u00a0GB")

    page.select_option("#range_choice", "last:90:day")
    with page.expect_response(_run_url(screen)):
        page.click("#run")
    page.wait_for_function("document.getElementById('run').textContent === 'Run'")
    page.wait_for_function(
        "() => document.getElementById('run-estimate').textContent.startsWith('~90\u00a0GB')",
        timeout=5000)
    assert errors == []


@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_a_run_the_cap_refused_stays_blocked(new_page, base_url, screen):
    """The warehouse refuses the run over the cap while a dry run comes in
    under it: the run's figures and its block stand, with no new estimate."""
    page, errors = _open(new_page, base_url, screen, under_cap=True)
    refused = {"ok": False, "over_cap": True, "bytes": 20 * GIB, "cap": 10 * GIB,
               "error": "Query exceeded limit for bytes billed"}
    page.route(_run_url(screen), lambda r: r.fulfill(
        status=400, content_type="application/json", body=json.dumps(refused)))
    # Before Run the changed form may be priced, on a slow machine: that one is never answered, so the
    # chip still owes the form a price after the run. The chip is watched from the run's answer on.
    asked = _estimate_url(screen)
    page.unroute(asked)
    page.route(asked, lambda r: _under_cap(r) if page.evaluate("() => window.__chip !== null") else None)
    page.evaluate("""() => { window.__chip = null;
      const send = window.fetch, chip = document.getElementById('run-estimate');
      window.fetch = async (...args) => {
        const answer = await send(...args);
        if (String(args[0]).endsWith('/run')) {
          window.__chip = [];
          new MutationObserver(() => window.__chip.push(chip.textContent))
            .observe(chip, {childList: true, characterData: true, subtree: true});
        }
        return answer;
      }; }""")
    page.select_option("#range_choice", "last:90:day")
    with page.expect_response(_run_url(screen)):
        page.click("#run")
    page.wait_for_function("document.getElementById('run').textContent === 'Run'")
    page.wait_for_timeout(1500)
    assert "Estimating…" not in page.evaluate("() => window.__chip")
    assert page.inner_text("#run-estimate").startswith("~20\u00a0GB")
    assert page.is_disabled("#run")
    assert errors == []


@pytest.mark.parametrize("screen", ["events", "funnel", "retention"])
def test_run_over_the_limit_waits_for_a_figure_over_it(new_page, base_url, screen):
    """Beside "Estimating…" the tickbox reads as a verdict nobody has reached."""
    page, errors = _open(new_page, base_url, screen, under_cap=True)
    held = []
    page.unroute(_estimate_url(screen))
    page.route(_estimate_url(screen), lambda r: held.append(r))
    page.select_option("#range_choice", "last:90:day")
    page.wait_for_function("document.getElementById('run-estimate').textContent === 'Estimating…'")
    page.wait_for_timeout(300)
    assert held, "the estimate was not sent"
    assert page.is_hidden("#cap-override")
    assert page.is_enabled("#run")

    held[-1].fulfill(status=200, content_type="application/json", body=json.dumps(
        {"ok": True, "bytes": 20 * GIB, "cap": 10 * GIB, "over_cap": True}))
    page.wait_for_function("() => !document.getElementById('cap-override').hidden")
    assert page.is_visible("#cap-override")
    assert page.is_disabled("#run")
    assert errors == []
