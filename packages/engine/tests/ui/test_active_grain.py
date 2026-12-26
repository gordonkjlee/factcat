"""Active users and the grain select in a real browser.

The refusal tooltip and the snap note are the server's sentences with the
entity label on screen filled in by the page; only a browser runs that fill.
"""

from __future__ import annotations

import pytest

from factcat_app.query import ACTIVE_GRAIN_SNAP_NOTE, active_grain_reason

from .test_volume_pane import MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

LABEL = "Kids' & Co"


def test_grain_refusal_and_snap_note_name_the_entity(new_page, base_url):
    mapping = {
        **MAPPING,
        "grain": "hour", "range_unit": "hour", "range_n": 24,
        "entity_label": "Kid", "entity_label_plural": LABEL,
        "series": [{"event": "signup_completed", "measure": "active", "window_days": 7}],
    }
    ev = _open(new_page, base_url, mapping)
    got = ev.page.evaluate("""() => ({
      grain: document.getElementById("grain").value,
      titles: [...document.getElementById("grain").options].filter((o) => o.disabled).map((o) => o.title),
      note: document.getElementById("run-note").textContent,
      shown: !document.getElementById("run-note").hidden,
    })""")
    assert ev.errors == []
    assert got["grain"] == "day"
    assert got["shown"] is True
    assert got["titles"] == [active_grain_reason({"entity_label": "Kid", "entity_label_plural": LABEL})] * 3
    assert got["titles"][0] == "Active kids' & co are counted over days. Choose Day, Week or Month."
    assert got["note"].strip() == "Time grain moved from Hour to Day: active kids' & co are counted over days."
    assert got["note"].strip() == (
        ACTIVE_GRAIN_SNAP_NOTE.replace("{grain}", "Hour").replace("{plural}", LABEL.lower())
    )
