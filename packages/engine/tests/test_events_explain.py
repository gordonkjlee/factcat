"""The Events breakdown explanations, the chart subtitle, the footnotes and series names.

Copy has one owner: the sentences live in ``filters.EXPLAIN`` and reach the
page through ``filter_ui``; the page fills in the entity, the event name and N.
The subtitle and footnotes are written on the server from the form that ran.
A filter that tells two series on one event apart joins their names.

Mutations that must fail:
- copy a description sentence into the page JS ->
  test_the_page_holds_no_sentence_the_server_owns
- drop a key from the SQL table -> test_both_wordings_have_every_key
- leave the filters out of ``_arm_label`` ->
  test_two_series_on_one_event_are_named_by_the_filter_that_tells_them_apart
- drop the numbering in ``series_labels`` -> test_two_identical_cards_keep_their_own_lines
- put a shared filter in the series name (skip the ``common`` subtraction) ->
  test_a_filter_every_series_shares_goes_in_the_subtitle_not_the_names
- quote the series literal by doubling quotes (``_sql_string``) ->
  test_each_series_literal_reads_back_as_its_label
- ``_empty_value`` back on the bare event label ->
  test_an_empty_period_reads_as_its_own_series_measure
- the subtitle cut clause without ``cut`` -> test_the_cut_appears_only_when_the_result_was_cut
- ``top_n_cut`` ignoring (other) -> test_top_n_cut_reads_the_result
- the as-of clause for each event -> test_the_as_of_clause_names_the_moment_and_the_source
- the approximate footnote with Exact on -> test_footnotes_name_caveats_only_when_they_apply
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import sqlglot
from fastapi.testclient import TestClient

from factcat.warehouses import ADAPTERS, QueryResult
from factcat_app import reports
from factcat_app.config import OPEN_REPORT_KEYS, load, save
from factcat_app.filters import EXPLAIN, explain_copy, filter_ui
from factcat_app.main import APP_DIR, app
from factcat_app.prefs import save as save_prefs
from factcat_app.query import (
    chart_footnotes,
    chart_subtitle,
    events_sql_from_form,
    fill_periods,
    series_labels,
    series_names,
    top_n_cut,
)

COPY = explain_copy("plain")

TEMPLATES = Path(APP_DIR) / "templates"

FORM = {
    "kind": "bigquery",
    "project": "p",
    "location": "EU",
    "table": "analytics.events",
    "entity": "account_id",
    "event_time": "occurred_at",
    "event_column": "event_name",
    "grain": "day",
    "range_mode": "last",
    "range_n": 7,
    "range_unit": "day",
    "exact": True,
}
IOS = {"column": "platform", "op": "is", "value": "iOS"}
ANDROID = {"column": "platform", "op": "is", "value": "Android"}
NOT_NULL = {"column": "country", "op": "is_not_null"}


def _cards(*filters, event="page_view", measure="uniques"):
    return [{"event": event, "measure": measure, "filters": list(f)} for f in filters]


def _text(clause) -> str:
    return "".join(seg.get("text", seg.get("sql", "")) for seg in clause["parts"])


def _sentences(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _sentences(item)


# --- One owner for the copy ----------------------------------------------------


def test_both_wordings_have_every_key():
    assert set(EXPLAIN["plain"]) == set(EXPLAIN["sql"])


def _page_sources() -> str:
    files = [TEMPLATES / "index.html", *sorted((TEMPLATES / "components").rglob("*.js")),
             *sorted((TEMPLATES / "components").rglob("*.html"))]
    return "\n".join(path.read_text(encoding="utf-8") for path in files)


def test_the_page_holds_no_sentence_the_server_owns():
    source = _page_sources()
    for vocab in ("plain", "sql"):
        for key, value in EXPLAIN[vocab].items():
            for sentence in _sentences(value):
                for fragment in re.split(r"\{\w+\}|`", sentence):
                    fragment = fragment.strip(" .,;:")
                    if len(fragment) >= 18:
                        assert fragment not in source, (vocab, key, fragment)
    # The option titles that held the old copy are gone with it.
    for gone in ("FILL_FROM_TITLE", "valueAtTitle", "ifMissingFillTitle", "One group per", 'id="breakdown-hint"'):
        assert gone not in source, gone


def test_every_key_the_page_asks_for_exists():
    source = _page_sources()
    asked = set(re.findall(r'"((?:desc|tip|sub)_\w*[a-z])"', source))
    asked |= set(re.findall(r'data-tip="(\w+)"', source))
    asked |= {f"desc_at_{v}" for v in ("event", "range_start", "range_end", "first_record", "latest_record")}
    assert asked, "the page asks for no explanation"
    assert asked <= set(EXPLAIN["plain"]), sorted(asked - set(EXPLAIN["plain"]))


def test_filter_ui_hands_the_table_in_the_users_wording():
    plain = filter_ui({"vocab": "plain"})["explain"]
    assert plain["desc_missing_null"] == "An event with no value counts under (null)."
    lower = filter_ui({"vocab": "sql", "sql_case": "lower"})["explain"]
    assert lower["desc_missing_null"] == "A `null` counts under (null)."
    assert lower["tip_if_missing"][1][0] == "keep `null`"
    assert explain_copy("sql")["desc_missing_null"] == "A `NULL` counts under (null)."


def test_the_page_renders_the_labels_and_the_help():
    save({**FORM, "series": _cards([]), "breakdown_column": "country"})
    html = TestClient(app).get("/events").text
    assert "Break down each series separately" in html
    assert "Value as of" in html and "Take value from" in html
    for tip in ("tip-bd-section", "tip-bd-other"):
        assert f'aria-controls="{tip}"' in html and f'id="{tip}"' in html
    assert '"desc_top": "Up to {n} lines, plus (other) and (null) when present."' in html
    save_prefs({"vocab": "sql"})
    html = TestClient(app).get("/events").text
    assert "`GROUP BY` per series" in html and "value as of" in html and "take value from" in html


# --- Series names ----------------------------------------------------------------


def test_two_series_on_one_event_are_named_by_the_filter_that_tells_them_apart():
    form = {**FORM, "series": _cards([IOS], [ANDROID])}
    assert series_labels(form) == ["page_view · platform is iOS", "page_view · platform is Android"]
    # The SQL wording is display only: the label and the statement do not move.
    sql = {**form, "vocab": "sql", "sql_case": "lower"}
    assert series_labels(sql) == series_labels(form)
    assert events_sql_from_form(sql) == events_sql_from_form(form)
    names = series_names(sql)
    assert [n["sql"] for n in names] == [
        [{"text": "page_view"}, {"text": " · "}, {"sql": "platform = 'iOS'"}],
        [{"text": "page_view"}, {"text": " · "}, {"sql": "platform = 'Android'"}],
    ]
    assert [n["plain"] for n in names] == [[{"text": n["label"]}] for n in names]


ODD = {"column": "platform", "op": "is", "value": "O'Brien\\x"}


@pytest.mark.parametrize("kind", sorted(ADAPTERS))
@pytest.mark.parametrize("vocab", ["plain", "sql"])
def test_each_series_literal_reads_back_as_its_label(kind, vocab):
    """An apostrophe or a backslash in a filter value survives the warehouse's
    own string rules: the literal parses back to exactly the label."""
    form = {**FORM, "kind": kind, "vocab": vocab, "sql_case": "lower", "series": _cards([ODD], [IOS])}
    sql = events_sql_from_form(form)
    tree = sqlglot.parse_one(sql, read=kind)
    read = [alias.this.this for alias in tree.find_all(sqlglot.exp.Alias)
            if alias.alias == "series" and isinstance(alias.this, sqlglot.exp.Literal)]
    assert read == series_labels(form)
    assert read[0] == "page_view · platform is O'Brien\\x"


def test_a_filter_every_series_shares_goes_in_the_subtitle_not_the_names():
    form = {**FORM, "series": _cards([NOT_NULL, IOS], [ANDROID, NOT_NULL])}
    assert series_labels(form) == ["page_view · platform is iOS", "page_view · platform is Android"]
    assert [_text(c) for c in chart_subtitle(form)] == ["country is not null"]


def test_series_on_different_events_keep_their_names():
    form = {**FORM, "series": _cards([], event="signup") + _cards([], event="checkout")}
    assert series_labels(form) == ["signup", "checkout"]
    form = {**FORM, "series": [
        {"kind": "any_of", "members": [{"event": "signup", "filters": [IOS]}, {"event": "checkout", "filters": [IOS]}]},
        {"event": "signup", "filters": []},
    ]}
    assert series_labels(form) == ["signup or checkout · platform is iOS", "signup"]


def test_two_identical_cards_keep_their_own_lines():
    form = {**FORM, "series": _cards([IOS], [IOS], [ANDROID])}
    labels = series_labels(form)
    assert labels == ["page_view · platform is iOS", "page_view · platform is iOS (2)",
                      "page_view · platform is Android"]


def test_an_active_series_keeps_its_window_after_the_filter():
    form = {**FORM, "entity_label": "Account", "entity_label_plural": "accounts", "series": [
        {"event": "page_view", "measure": "active", "window_days": 7, "filters": [IOS]},
        {"event": "page_view", "measure": "active", "window_days": 7, "filters": [ANDROID]},
    ]}
    assert series_labels(form) == [
        "page_view · platform is iOS · Weekly active accounts (7 days)",
        "page_view · platform is Android · Weekly active accounts (7 days)",
    ]


def test_an_empty_period_reads_as_its_own_series_measure():
    """A count card fills an empty day with 0, a sum card on the same event with a gap."""
    form = {**FORM, "series": [
        {"event": "purchase", "measure": "total", "filters": [IOS]},
        {"event": "purchase", "measure": "sum", "of": "amount", "on": "property", "filters": [ANDROID]},
    ]}
    count, total = series_labels(form)
    rows = fill_periods(
        [{"bucket": "2026-01-01", "series": count, "value": 3},
         {"bucket": "2026-01-01", "series": total, "value": 9.5}],
        {**form, "range_mode": "custom", "custom_kind": "absolute",
         "start_date": "2026-01-01", "end_date": "2026-01-02"},
    )
    later = {r["series"]: r["value"] for r in rows if r["bucket"] == "2026-01-02"}
    assert later == {count: 0, total: None}


def test_a_saved_report_runs_with_the_new_names(monkeypatch):
    form = {**FORM, "series": _cards([IOS], [ANDROID])}
    save(form)
    saved = reports.save_current("events", form, "Two platforms", as_new=True)
    save({**FORM, "series": _cards([]), OPEN_REPORT_KEYS["events"]: ""})
    reports.open_report(saved["id"], force=True)
    reopened = load()
    assert reopened["series"] == form["series"]
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    body = TestClient(app).post("/api/run", json=reopened).json()
    assert body["ok"] is True, body
    assert body["series_order"] == ["page_view · platform is iOS", "page_view · platform is Android"]


# --- Subtitle -----------------------------------------------------------------


def test_no_subtitle_when_nothing_applies():
    assert chart_subtitle({**FORM, "series": _cards([])}) == []
    assert chart_subtitle({**FORM, "series": _cards([]), "breakdown_column": "country"}, cut=False) == []


def test_the_cut_appears_only_when_the_result_was_cut():
    form = {**FORM, "series": _cards([]), "breakdown_column": "country", "top_n": 8}
    assert chart_subtitle(form, cut=False) == []
    assert [_text(c) for c in chart_subtitle(form, cut=True)] == ["Top 8 country values; the rest in (other)"]
    off = {**form, "include_other": False}
    # With Show (other) off the rest is dropped unseen: name the Top N, claim nothing more.
    assert [_text(c) for c in chart_subtitle(off, cut=True)] == ["Top 8 country values"]
    sql = chart_subtitle({**form, "vocab": "sql"}, cut=True)[0]["parts"]
    assert sql == [{"text": "Top 8 "}, {"sql": "country"}, {"text": " values; the rest in (other)"}]


def test_top_n_cut_reads_the_result():
    form = {**FORM, "series": _cards([]), "breakdown_column": "country", "top_n": 2}
    two = [{"bucket": "d", "country": c, "value": 1} for c in ("GB", "US")]
    assert top_n_cut(form, two) is False
    assert top_n_cut(form, two + [{"bucket": "d", "country": "(other)", "value": 1}]) is True
    # Show (other) off: a series that filled all N groups is taken as cut.
    off = {**form, "include_other": False}
    assert top_n_cut(off, two) is True
    assert top_n_cut(off, two[:1] + [{"bucket": "d", "country": None, "value": 1}]) is False
    assert top_n_cut({**form, "breakdown_column": ""}, two) is False


def test_top_n_cut_reads_a_group_column_with_our_prefix():
    form = {**FORM, "breakdown_column": "fc_roll", "top_n": 2, "include_other": True, "series": [
        {"event": "a", "measure": "active", "window_days": 7}, {"event": "b", "measure": "total"}]}
    arm = series_labels(form)[0]
    row = {"bucket": "d", "series": arm, "fc_roll_": 1, "value": 1}
    assert top_n_cut(form, [{**row, "fc_roll": "(other)"}]) is True
    # Our own flag is never a group.
    assert top_n_cut({**form, "include_other": False}, [
        {**row, "fc_roll": "x", "fc_roll_": flag} for flag in (0, 1)]) is False


def test_top_n_cut_finds_other_joined_onto_a_series_name():
    form = {**FORM, "series": _cards([IOS], [ANDROID]), "breakdown_by_series": True}
    for card in form["series"]:
        card["breakdowns"] = [{"breakdown_column": "country"}]
    rows = [{"bucket": "d", "series": "page_view · platform is iOS · (other)", "value": 1}]
    assert top_n_cut(form, rows) is True
    rows = [{"bucket": "d", "series": "page_view · platform is iOS · GB", "value": 1}]
    assert top_n_cut(form, rows) is False


def test_the_as_of_clause_names_the_moment_and_the_source():
    def clause(**slot):
        form = {**FORM, "series": _cards([]), "breakdowns": [{"breakdown_column": "country", **slot}]}
        return [_text(c) for c in chart_subtitle(form)]

    assert clause(value_at="event") == []
    assert clause(value_at="event", if_missing="fill", fill_from_event="plan_changed") == [
        "country filled from plan_changed"]
    assert clause(value_at="event", if_missing="fill") == ["country filled from any event"]
    assert clause(value_at="event", fill_from_event="plan_changed") == []
    assert clause(value_at="range_start") == ["country as of range start"]
    assert clause(value_at="range_end", fill_from_event="plan_changed") == [
        "country as of range end, filled from plan_changed"]
    assert clause(value_at="first_record", fill_from_event="__charted__") == [
        "country as of first ever, filled from charted events"]
    assert clause(value_at="latest_record", fill_from_expr="plan IS NOT NULL") == [
        "country as of latest ever, filled from events matching plan IS NOT NULL"]
    form = {**FORM, "vocab": "sql", "series": _cards([]),
            "breakdowns": [{"breakdown_column": "country", "value_at": "first_record", "fill_from_expr": "a`b"}]}
    parts = chart_subtitle(form)[0]["parts"]
    # Caller SQL is its own segment, never put inside marks it contains.
    assert {"sql": "a`b"} in parts
    assert _text(chart_subtitle(form)[0]).startswith("country as of first non-null ever")


def test_clauses_come_in_order_filters_cut_as_of():
    form = {**FORM, "vocab": "sql", "series": _cards([IOS, NOT_NULL]), "top_n": 8,
            "breakdowns": [{"breakdown_column": "country", "value_at": "range_start"}]}
    clauses = chart_subtitle(form, cut=True)
    assert [c["kind"] for c in clauses] == ["filter", "filter", "cut", "as_of"]
    assert [_text(c) for c in clauses[:2]] == ["WHERE platform = 'iOS'", "AND country IS NOT NULL"]
    lower = chart_subtitle({**form, "sql_case": "lower"}, cut=True)
    assert [_text(c) for c in lower[:2]] == ["where platform = 'iOS'", "and country is not null"]


def test_an_expression_filter_is_shown_as_its_sql():
    form = {**FORM, "series": _cards([{"expr": "amount > 10"}])}
    assert chart_subtitle(form)[0]["parts"] == [{"sql": "amount > 10"}]



def test_one_filter_typed_two_ways_is_still_shared():
    """Mutation: key filters by their raw clause text again and the filter is
    named on both series instead of once in the subtitle."""
    form = {**FORM, "series": _cards([{"expr": "amount>10"}, IOS], [{"expr": "amount  >  10"}, ANDROID])}
    assert series_labels(form) == ["page_view · platform is iOS", "page_view · platform is Android"]
    assert chart_subtitle(form)[0]["parts"] == [{"sql": "amount>10"}]
    form = {**FORM, "series": _cards([{"expr": "a > 1 and b < 2"}], [{"expr": "a > 1 AND b < 2"}])}
    assert series_labels(form) == ["page_view", "page_view (2)"]
    form = {**FORM, "series": _cards([{"expr": "amount > 10"}], [{"expr": "amount > 11"}])}
    assert series_labels(form) == ["page_view · amount > 10", "page_view · amount > 11"]

# --- Footnotes --------------------------------------------------------------------


def test_footnotes_name_caveats_only_when_they_apply():
    form = {**FORM, "series": _cards([])}
    assert chart_footnotes(form) == []
    assert chart_footnotes({**form, "exact": False}) == [COPY["foot_approx"]]
    assert chart_footnotes({**form, "exact": False, "series": _cards([], measure="total")}) == []
    assert chart_footnotes({**form, "reporting_timezone": "Europe/London"}) == ["Times in Europe/London."]
    assert chart_footnotes({**form, "week_start": "sunday"}) == []
    assert chart_footnotes({**form, "week_start": "sunday", "grain": "week"}) == ["Weeks start on Sunday."]


# --- The run ------------------------------------------------------------------------


def test_a_run_words_the_result_and_saves_no_preference(monkeypatch):
    save_prefs({"vocab": "sql"})
    warehouse = MagicMock()
    warehouse.run.return_value = QueryResult(rows=[
        {"bucket": "2026-01-05", "country": c, "value": 1} for c in ("GB", "(other)")
    ])
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: warehouse)
    form = {**FORM, "exact": False, "series": _cards([IOS]), "breakdown_column": "country"}
    body = TestClient(app).post("/api/run", json=form).json()
    assert body["ok"] is True, body
    assert [c["kind"] for c in body["subtitle"]] == ["filter", "cut"]
    assert body["subtitle"][0]["parts"] == [{"sql": "WHERE platform = 'iOS'"}]
    assert body["footnotes"] == [COPY["foot_approx"]]
    stored = json.loads(Path(__import__("os").environ["FACTCAT_CONFIG"]).read_text(encoding="utf-8"))
    assert "vocab" not in stored and "sql_case" not in stored
    two = {**FORM, "series": _cards([IOS], [ANDROID])}
    warehouse.run.return_value = QueryResult(rows=[])
    body = TestClient(app).post("/api/run", json=two).json()
    # The rows carry the plain label; the SQL wording rides beside it for display.
    assert body["series_order"] == ["page_view · platform is iOS", "page_view · platform is Android"]
    assert [n["sql"][-1] for n in body["series_names"]] == [
        {"sql": "platform = 'iOS'"}, {"sql": "platform = 'Android'"}]
    pane = TestClient(app).post("/api/sql", json=two).json()["sql"]
    assert "'page_view · platform is iOS' AS series" in pane
