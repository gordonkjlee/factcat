"""The Exact hint, in every case, in the caller's own words (code.md § Saying things on screen).

Mutations that must fail:
- build the plural by adding "s" -> test_the_hint_uses_the_mappings_own_plural
- drop the warehouse's cost sentence -> test_each_measure_says_what_on_and_off_mean
"""

from __future__ import annotations

import pytest

from .test_volume_pane import MAPPING, _open

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

COMPANIES = {**MAPPING, "entity_label": "Company", "entity_label_plural": "Companies"}


def _hint(ev, measure):
    page = ev.page
    page.select_option(".event-card .series-measure", measure)
    page.wait_for_timeout(150)
    return page.inner_text("#exact-label"), page.inner_text("#exact-hint")


def test_the_hint_uses_the_mappings_own_plural(new_page, base_url):
    ev = _open(new_page, base_url, mapping=COMPANIES)
    _, hint = _hint(ev, "uniques")
    assert "every one of the companies exactly" in hint, hint
    assert "companys" not in hint and "entitys" not in hint
    assert ev.errors == []


@pytest.mark.parametrize("kind,cost", [("bigquery", "Costs the same either way."),
                                       ("snowflake", "On takes a little longer.")])
def test_each_measure_says_what_on_and_off_mean(new_page, base_url, kind, cost):
    mapping = dict(COMPANIES, kind=kind)
    if kind == "snowflake":
        mapping.update(account="xy12345", user="ANALYST", warehouse="WH", database="DB", schema="S",
                       private_key_path="k.p8", table="DB.S.EVENTS")
    ev = _open(new_page, base_url, mapping=mapping)
    seen = {m: _hint(ev, m) for m in ("uniques", "average")}
    assert seen["uniques"] == ("Exact unique counts",
                               "Counts every one of the companies exactly. Off is faster and can be slightly out. " + cost)
    assert seen["average"][1].startswith("The average divides by unique companies. ")
    for label, hint in seen.values():
        assert hint.endswith(cost) and "HyperLogLog" not in hint and "·" not in hint, hint
    assert ev.errors == []
