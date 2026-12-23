"""Retention says who counts in plain sentences (code.md § Saying things on screen).

Mutations that must fail:
- show the date picker without the link being used -> test_another_date_hides_behind_a_link_until_asked
- show the SQL note when the "comes back" step is an event -> test_the_sql_note_shows_only_for_a_sql_step
- leave the heading without the entity's own name -> test_the_headings_read_as_a_sentence
"""

from __future__ import annotations

import pytest

from .test_report_layout import COLUMNS, Screen

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

WITH_SIGNUP_DATE = COLUMNS + [{"name": "signed_up_at", "type": "TIMESTAMP"}]


def test_the_headings_read_as_a_sentence(new_page, base_url):
    s = Screen(new_page, base_url, "retention", entity_label="Workspace")
    page = s.page
    assert page.text_content("#start-title-text") == "Starts when a workspace"
    assert page.text_content("#card-return-title") == "Comes back when it"
    assert page.inner_text("#start-hint-text") == "Each workspace counts once, from the first time it ever did this."
    assert "·" not in page.inner_text("#start-band")
    assert s.errors == []


def test_another_date_hides_behind_a_link_until_asked(new_page, base_url):
    s = Screen(new_page, base_url, "retention", columns=WITH_SIGNUP_DATE)
    page = s.page
    assert page.is_hidden("#entry-time-wrap") and page.is_visible("#entry-time-open")
    page.click("#entry-time-open")
    assert page.is_visible("#entry-time-wrap") and page.is_hidden("#entry-time-open")
    assert page.inner_text("#entry-time-wrap label") == "Its first time is read from"
    assert "signed_up_at" in page.locator("#entry-time option").all_inner_texts()
    assert s.errors == []


def test_no_other_date_offers_no_link(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    assert s.page.is_hidden("#entry-time-open") and s.page.is_hidden("#entry-time-wrap")


def test_a_chosen_date_opens_with_its_picker(new_page, base_url):
    start = {"mode": "event", "event": "signup_completed", "filters": [], "sql": "", "entry_time": "signed_up_at"}
    s = Screen(new_page, base_url, "retention", columns=WITH_SIGNUP_DATE, retention_start=start)
    assert s.page.is_visible("#entry-time-wrap") and s.page.input_value("#entry-time") == "signed_up_at"


def test_the_sql_note_shows_only_for_a_sql_step(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    page = s.page
    assert page.is_hidden("#return-hint")
    page.click("#card-return .card-mode")
    assert page.is_visible("#return-hint")
    assert "offset_days (days since it started)" in page.inner_text("#return-hint")
    # Back to an event: the note has text now, and must still go.
    page.click("#card-return .card-mode")
    assert page.is_hidden("#return-hint")
    assert s.errors == []


def test_a_sql_step_counts_in_a_period_rather_than_coming_back(new_page, base_url):
    """Nobody comes back to a condition. Mutation: leave the heading or the
    toolbar label on the event words in SQL mode, or keep them there after
    switching back -> red."""
    s = Screen(new_page, base_url, "retention")
    page = s.page
    page.click("#card-return .card-mode")
    assert page.text_content("#card-return-title") == "Counts in a period when"
    assert page.inner_text("#retained-mode-label") == "Counts"
    page.click("#card-return .card-mode")
    assert page.text_content("#card-return-title") == "Comes back when it"
    assert page.inner_text("#retained-mode-label") == "Comes back"
    assert page.inner_text("label[for=cohort_bucket]") == "One row per"
    assert s.errors == []


def test_the_toolbar_reads_in_plain_words(new_page, base_url):
    s = Screen(new_page, base_url, "retention")
    page = s.page
    assert page.inner_text("#retained-mode-label") == "Comes back"
    assert [page.inner_text("#mode-on"), page.inner_text("#mode-after")] == ["In that period", "Or later"]
    assert "Started in" in page.inner_text(".results-toolbar")
