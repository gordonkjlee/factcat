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
    assert "Counts every company exactly" in hint, hint
    assert "companys" not in hint and "entitys" not in hint
    assert ev.errors == []


@pytest.mark.parametrize("kind,cost", [("bigquery", "Where you pay for data read, it costs the same either way. "
                                                    "(BigQuery bills some projects by time instead.)"),
                                       ("snowflake", "On can cost a little more.")])
def test_each_measure_says_what_on_and_off_mean(new_page, base_url, kind, cost):
    mapping = dict(COMPANIES, kind=kind)
    if kind == "snowflake":
        mapping.update(account="xy12345", user="ANALYST", warehouse="WH", database="DB", schema="S",
                       private_key_path="k.p8", table="DB.S.EVENTS")
    ev = _open(new_page, base_url, mapping=mapping)
    seen = {m: _hint(ev, m) for m in ("uniques", "average", "median", "distinct")}
    assert seen["uniques"] == ("Exact unique counts",
                               "Counts every company exactly. Off is faster and can be slightly out. " + cost)
    assert seen["average"][1].startswith("The average divides by unique companies. ")
    assert seen["median"] == ("Exact median", "Works out the median exactly. Off is faster and can be slightly out. " + cost)
    assert seen["distinct"] == ("Exact distinct counts",
                                "Counts every distinct value exactly. Off is faster and can be slightly out. " + cost)
    for label, hint in seen.values():
        assert hint.endswith(cost) and "HyperLogLog" not in hint and "·" not in hint, hint
    # Off is the faster one; On's line is about cost, never the same speed fact twice.
    assert "takes a little longer" not in seen["uniques"][1]
    assert ev.errors == []
