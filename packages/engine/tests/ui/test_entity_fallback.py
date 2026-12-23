"""A mapping with no entity label names the entity by its id column on every screen.

Mutations that must fail:
- put back `|| "User"` in Events' applyMeasureLabels -> test_events_names_the_id_column
- leave Retention's SETUP_ENTITY blank without a label -> test_retention_names_the_id_column
- put back "Entities" in Retention's entitiesWord -> test_another_unlabelled_table_names_its_id_column
"""

from __future__ import annotations

import pytest

from .test_report_layout import OTHER_SOURCE, Screen

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

BLANK = {"entity_label": "", "entity_label_plural": ""}


def test_events_names_the_id_column(new_page, base_url):
    s = Screen(new_page, base_url, "events", **BLANK)
    got = s.page.evaluate("""() => {
      const sel = document.querySelector("select[name=measure]");
      const text = (v) => [...sel.options].find((o) => o.value === v).textContent.trim();
      return {uniques: text("uniques"), average: text("average"), active: text("active_7")};
    }""")
    assert got == {
        "uniques": "Unique account_id",
        "average": "Average per account_id",
        "active": "Weekly active account_id",
    }
    assert s.errors == []


def test_funnel_names_the_id_column(new_page, base_url):
    s = Screen(new_page, base_url, "funnel", **BLANK)
    heads = s.page.locator("#result-table th").all_inner_texts()
    assert "account_id" in heads and "Entities" not in heads
    assert s.errors == []


def test_retention_names_the_id_column(new_page, base_url):
    s = Screen(new_page, base_url, "retention", **BLANK)
    page = s.page
    assert page.text_content("#table-entities") == "account_id"
    assert page.text_content("#start-title-text") == "Starts when an account_id"
    assert s.errors == []


def test_another_unlabelled_table_names_its_id_column(new_page, base_url):
    source = {**OTHER_SOURCE, "entity_label_plural": ""}
    s = Screen(new_page, base_url, "retention", retention_source=source)
    page = s.page
    assert page.text_content("#table-entities") == "subscription_id"
    assert page.text_content("#start-title-text") == "Starts when a subscription_id"
    assert page.get_attribute("#src-label", "placeholder") == "subscription_id"
    assert s.errors == []
