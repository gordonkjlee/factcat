"""A mapping with no entity label names the entity by its id column on every screen.

Mutations that must fail:
- put back `|| "User"` in Events' applyMeasureLabels -> test_events_names_the_id_column
- leave Retention's SETUP_ENTITY blank without a label -> test_retention_names_the_id_column
- put back "Entities" in Retention's entitiesWord -> test_another_unlabelled_table_names_its_id_column
- read the hidden inputs again in pluralWord (label, no plural) -> test_events_words_agree_with_a_label_and_no_plural
- let Retention say "a " before no id column -> test_another_table_with_no_id_column_drops_the_noun
- start Funnel's caption with the bare id column -> test_the_funnel_caption_reads_as_a_sentence[unlabelled]
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from factcat.warehouses import QueryResult

from .test_funnel_caption import _mapping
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


@pytest.mark.parametrize(("labels", "head", "late"), [
    (BLANK, "Every account_id that did step 1 ", " An account_id that started in the last 7 days may still convert."),
    ({"entity_label": "Account", "entity_label_plural": "Accounts"},
     "Accounts that did step 1 ", " Accounts that started in the last 7 days may still convert."),
], ids=["unlabelled", "labelled"])
def test_the_funnel_caption_reads_as_a_sentence(new_page, base_url, monkeypatch, labels, head, late):
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda *a, **kw: warehouse)
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**_mapping(1), **labels}), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 1000})
    page.goto(f"{base_url}/funnel")
    page.wait_for_load_state("networkidle")
    with page.expect_response("**/api/funnel/run"):
        page.click("#run")
    caption = page.locator("#funnel-caption")
    caption.wait_for(state="visible", timeout=15000)
    text = caption.inner_text().strip()
    assert text.startswith(head) and text.endswith(late), text


def test_events_words_agree_with_a_label_and_no_plural(new_page, base_url):
    s = Screen(new_page, base_url, "events", entity_label="Kid", entity_label_plural="")
    got = s.page.evaluate("""() => {
      const sel = document.querySelector("select[name=measure]");
      const text = (v) => [...sel.options].find((o) => o.value === v).textContent.trim();
      return {uniques: text("uniques"), active: text("active_7"), one: entityWord(), many: pluralWord()};
    }""")
    assert got == {"uniques": "Unique Kids", "active": "Weekly active kids", "one": "kid", "many": "kids"}
    assert s.errors == []


def test_another_table_with_no_id_column_drops_the_noun(new_page, base_url):
    source = {**OTHER_SOURCE, "entity_label_plural": "", "entity": ""}
    s = Screen(new_page, base_url, "retention", retention_source=source,
               retention_return={"mode": "event", "event": "", "filters": [], "sql": ""})
    page = s.page
    assert page.text_content("#start-title-text") == "Starts when"
    assert page.inner_text("#start-hint-text") == "Pick an Entity above."
    assert page.evaluate("cardsIncomplete()") == "Pick what brings it back."
    assert s.errors == []


def test_setup_table_takes_the_servers_article(new_page, base_url):
    s = Screen(new_page, base_url, "retention", entity="uuid", entity_label="", entity_label_plural="")
    assert s.page.text_content("#start-title-text") == "Starts when a uuid"
    assert s.errors == []
