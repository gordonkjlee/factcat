"""Funnel and Retention keep their own layout: panes, panel and chart height.

Each report screen renders its pane state from its own keys in the mapping
file, saves them through its own endpoint, and never reads or writes Events'
keys; a saved report never holds any of them.

Mutations that must fail:
- render the Funnel chart pane from ``pane_chart_open`` (Events' key)
  -> test_each_screen_renders_its_panes_from_its_own_keys
- point query-panel.js's saveLayout at "/api/save" on every screen
  -> test_each_screen_posts_its_layout_to_its_own_endpoint
- drop FUNNEL_LAYOUT_KEYS from /api/funnel/save -> test_the_save_endpoint_takes_its_own_layout_keys_only
- drop "layout_config_side" from RETENTION_LAYOUT_KEYS -> test_every_screen_saves_the_panel_side_under_one_key
- render the side from a screen-prefixed key -> test_the_panel_side_is_one_setting_on_every_screen
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from factcat_app.config import (
    FUNNEL_LAYOUT_KEYS,
    REPORT_KEYS,
    RETENTION_LAYOUT_KEYS,
    config_path,
)
from factcat_app.main import app

MAPPING = {
    "kind": "bigquery", "project": "p", "location": "EU", "table": "analytics.events",
    "entity": "account_id", "event_time": "occurred_at", "event_column": "event_name",
}
PANES = {"funnel": ("chart", "table", "sql"), "retention": ("chart", "cohorts", "table", "sql")}


def _write(**extra) -> None:
    config_path().write_text(json.dumps({**MAPPING, **extra}), encoding="utf-8")


def _closed(html: str, pane: str) -> bool:
    match = re.search(rf'<section class="pane pane-{pane}( closed)?">', html)
    assert match, pane
    return bool(match.group(1))


@pytest.mark.parametrize("screen", ["funnel", "retention"])
def test_each_screen_renders_its_panes_from_its_own_keys(screen):
    panes = PANES[screen]
    # Events' keys say the opposite of the screen's, so a page reading the wrong one shows it.
    _write(**{f"pane_{p}_open": True for p in panes},
           **{f"{screen}_pane_{p}_open": False for p in panes},
           **{f"{screen}_layout_config_collapsed": True, f"{screen}_layout_config_px": 420,
              f"{screen}_layout_chart_px": 333, "layout_config_px": 300, "layout_chart_px": 222})
    html = TestClient(app).get(f"/{screen}").text
    for pane in panes:
        assert _closed(html, pane), pane
        assert f'data-pane="{pane}" aria-expanded="false"' in html, pane
    assert 'class="workspace-form config-collapsed" style="--fc-config-col: 420px"' in html
    assert 'style="--fc-chart-px: 333px"' in html
    assert 'id="config-toggle" class="col-toggle" aria-expanded="false"' in html
    assert re.search(r'id="row-divider"[^>]* hidden>', html)

    _write(**{f"pane_{p}_open": False for p in panes}, **{f"{screen}_pane_{p}_open": True for p in panes})
    html = TestClient(app).get(f"/{screen}").text
    for pane in panes:
        assert not _closed(html, pane), pane
    assert '<form id="f" class="workspace-form">' in html
    assert not re.search(r'id="row-divider"[^>]* hidden>', html)
    events = TestClient(app).get("/events").text
    assert _closed(events, "chart") and _closed(events, "table")


@pytest.mark.parametrize("screen,url", [("events", "/api/save"), ("funnel", "/api/funnel/save"),
                                        ("retention", "/api/retention/save")])
def test_each_screen_posts_its_layout_to_its_own_endpoint(screen, url):
    _write()
    html = TestClient(app).get(f"/{'events' if screen == 'events' else screen}").text
    prefix = "" if screen == "events" else screen + "_"
    assert f'post("{url}", patch)' in html
    assert f"saveLayout({{ {prefix}layout_config_collapsed: collapsed }})" in html
    assert f"saveLayout({{ {prefix}layout_chart_px: chartHeightPx }})" in html
    if screen != "events":
        assert f'saveLayout({{["{prefix}pane_" + name + "_open"]: open}})' in html
        assert 'post("/api/save"' not in html


@pytest.mark.parametrize("screen,keys", [("funnel", FUNNEL_LAYOUT_KEYS), ("retention", RETENTION_LAYOUT_KEYS)])
def test_the_save_endpoint_takes_its_own_layout_keys_only(screen, keys):
    _write(pane_table_open=True, layout_config_px=0)
    client = TestClient(app)
    body = {key: (77 if key.endswith("_px") else key.endswith("_collapsed")) for key in keys}
    body.update(pane_table_open=False, layout_config_px=999)
    assert client.post(f"/api/{screen}/save", json=body).json()["ok"]
    stored = json.loads(config_path().read_text(encoding="utf-8"))
    for key in keys:
        assert stored[key] == body[key], key
    assert stored["pane_table_open"] is True
    assert stored["layout_config_px"] == 0


def test_layout_keys_never_join_a_saved_report():
    every_form_key = {k for keys in REPORT_KEYS.values() for k in keys}
    assert not every_form_key & (set(FUNNEL_LAYOUT_KEYS) | set(RETENTION_LAYOUT_KEYS))
    assert {k.split("_", 1)[1] for k in FUNNEL_LAYOUT_KEYS if k != "layout_config_side"} == {
        "pane_chart_open", "pane_table_open", "pane_sql_open",
        "layout_config_px", "layout_config_collapsed", "layout_chart_px"}
    assert "retention_pane_cohorts_open" in RETENTION_LAYOUT_KEYS


SCREEN_URLS = (("events", "/api/save"), ("funnel", "/api/funnel/save"), ("retention", "/api/retention/save"))


def _form_tag(html: str) -> str:
    match = re.search(r'<form id="f"[^>]*>', html)
    assert match
    return match.group(0)


def test_the_panel_side_is_one_setting_on_every_screen():
    # Each screen's own prefixed key says left, so a page reading one of those shows it.
    _write(layout_config_side="right", funnel_layout_config_side="left", retention_layout_config_side="left")
    for screen, _ in SCREEN_URLS:
        html = TestClient(app).get(f"/{screen}").text
        assert "dock-right" in _form_tag(html), screen
        assert 'title="Move panel to the left"' in html, screen
    for side in ("left", "sideways"):
        _write(layout_config_side=side)
        for screen, _ in SCREEN_URLS:
            html = TestClient(app).get(f"/{screen}").text
            assert "dock-right" not in _form_tag(html), (screen, side)
            assert 'title="Move panel to the right"' in html, (screen, side)


@pytest.mark.parametrize("screen,url", SCREEN_URLS)
def test_every_screen_saves_the_panel_side_under_one_key(screen, url):
    _write()
    html = TestClient(app).get(f"/{screen}").text
    assert 'saveLayout({ layout_config_side: right ? "right" : "left" })' in html
    assert TestClient(app).post(url, json={"layout_config_side": "right"}).json()["ok"]
    stored = json.loads(config_path().read_text(encoding="utf-8"))
    assert stored["layout_config_side"] == "right"
    assert not any(k.endswith("_layout_config_side") for k in stored)


@pytest.mark.parametrize("screen", ["funnel", "retention"])
def test_each_pane_reads_its_own_key(screen):
    """Every pane set apart from its neighbours, so a pane reading a sibling's key shows it."""
    panes = PANES[screen]
    for flip in (False, True):
        want = {p: (i % 2 == 0) != flip for i, p in enumerate(panes)}
        _write(**{f"{screen}_pane_{p}_open": v for p, v in want.items()},
               **{f"pane_{p}_open": not v for p, v in want.items()})
        html = TestClient(app).get(f"/{screen}").text
        for pane, open_ in want.items():
            assert _closed(html, pane) is not open_, (flip, pane)
            assert f'data-pane="{pane}" aria-expanded="{"true" if open_ else "false"}"' in html, (flip, pane)


@pytest.mark.parametrize("screen", ["funnel", "retention"])
def test_a_report_screen_never_writes_events_range_keys(screen, monkeypatch):
    """The page drops the control's Events-named fields; the server would ignore them anyway."""
    _write(range_mode="last", range_n=30)
    html = TestClient(app).get(f"/{screen}").text
    assert "const d = withoutRangeFields(Object.fromEntries(new FormData(form).entries()));" in html
    flat = {"range_mode": "custom", "range_n": 3, "start_date": "2026-01-01", "end_date": "2026-01-02",
            "custom_kind": "absolute", "include_current": "on"}
    assert TestClient(app).post(f"/api/{screen}/save", json={**flat, f"{screen}_range": {
        "range_mode": "last", "range_n": 7, "range_unit": "day", "include_current": False}}).json()["ok"]
    stored = json.loads(config_path().read_text(encoding="utf-8"))
    assert stored["range_mode"] == "last" and stored["range_n"] == 30
    assert stored[f"{screen}_range"]["include_current"] is False


@pytest.mark.parametrize("screen", ["funnel", "retention"])
def test_a_run_shows_the_sql_in_the_users_case(screen, monkeypatch):
    """The SQL pane after Run matched the pane before it only in upper case.
    Mutation: return the raw statement from the run endpoint -> red."""
    from types import SimpleNamespace

    from factcat_app import main
    from factcat_app.prefs import prefs_path

    sent = []

    class Fake:
        dialect = "bigquery"

        def run(self, sql, dry_run=False, **kw):
            sent.append(sql)
            return SimpleNamespace(rows=[], bytes_processed=1, bytes_billed=1, job_id=None)

    monkeypatch.setattr(main, "connect", lambda kind, **kw: Fake())
    prefs_path().write_text(json.dumps({"vocab": "sql", "sql_case": "lower"}), encoding="utf-8")
    form = {**MAPPING, "funnel_steps": [{"event": "a"}, {"event": "b"}],
            "retention_return": {"mode": "any"}}
    data = TestClient(app).post(f"/api/{screen}/run", json=form).json()
    assert data["ok"], data
    assert "select" in data["sql"] and "SELECT" not in data["sql"]
    assert "SELECT" in sent[0]
