"""Retention says who counts in plain sentences (code.md § Saying things on screen).

Mutations that must fail:
- show the date picker without the link being used -> test_another_date_hides_behind_a_link_until_asked
- show the SQL note when the "comes back" step is an event -> test_the_sql_note_shows_only_for_a_sql_step
- leave the heading without the entity's own name -> test_the_headings_read_as_a_sentence
"""

from __future__ import annotations

import pytest

from .test_report_layout import COLUMNS, Screen, _Fake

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


SNOWFLAKE = {"kind": "snowflake", "account": "acme-demo", "user": "ANALYST", "warehouse": "DEMO_WH",
             "private_key_path": "rsa_key.p8", "database": "ANALYTICS", "schema": "MARTS", "table": "ANALYTICS.MARTS.EVENTS"}
CONDITION = {"mode": "sql", "event": "", "filters": [], "sql": "period_index <= 2"}


@pytest.fixture()
def asked(monkeypatch) -> list[str]:
    """Every statement that reaches the warehouse."""
    sent: list[str] = []

    class Heard(_Fake):
        def run(self, sql, dry_run=False, **kw):
            sent.append(sql)
            return super().run(sql, dry_run=dry_run, **kw)

    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: Heard(kind))
    return sent


@pytest.mark.parametrize("saved_report", [False, True])
@pytest.mark.parametrize("kind", ["bigquery", "snowflake"])
def test_a_name_the_table_also_has_is_refused_in_the_page(new_page, base_url, asked, kind, saved_report):
    """The reason stands under the cat without backticks and, with the chart
    closed, in the form's error line with the name set as code. The warehouse is
    never asked. Mutations: skip the app's check, or put the reason under the cat
    without ``unmarked`` -> red."""
    column = {"name": "PERIOD_INDEX" if kind == "snowflake" else "period_index", "type": "NUMERIC"}
    s = Screen(new_page, base_url, "retention", columns=COLUMNS + [column],
               retention_return=CONDITION, **(SNOWFLAKE if kind == "snowflake" else {}))
    page = s.page
    if saved_report:
        page.click("#report-save")
        page.wait_for_function("() => document.getElementById('report-state').textContent.startsWith('Saved ')")
        s.open()
        assert page.inner_text("#report-state").startswith("Saved ")
    assert page.evaluate("typeof unmarked") == "function"
    page.click("#run")
    under_cat = page.locator("#empty-copy")
    under_cat.get_by_text("cannot tell which of the two you mean").wait_for()
    text = under_cat.text_content()
    assert text.startswith("This table has its own column called period_index, and your condition")
    assert text.endswith("then pick the view in Setup.") and "`" not in text
    page.click('.pane-toggle[data-pane="chart"]')
    page.click("#run")
    error = page.locator("#error")
    error.locator("code").first.wait_for()
    assert error.text_content() == text
    assert error.locator("code.fc-sql").all_text_contents() == ["period_index"] * 2
    assert asked == [] and s.errors == []


@pytest.mark.parametrize("kind", ["bigquery", "snowflake"])
@pytest.mark.parametrize("columns", [[], COLUMNS], ids=["empty", "old"])
def test_a_list_without_the_column_leaves_the_refusal_to_the_warehouse(new_page, base_url, asked, kind, columns):
    s = Screen(new_page, base_url, "retention", retention_return=CONDITION,
               **{**(SNOWFLAKE if kind == "snowflake" else {}), "columns": columns})
    s.run()
    assert any("period_index <= 2" in sql for sql in asked)
    assert s.errors == []
