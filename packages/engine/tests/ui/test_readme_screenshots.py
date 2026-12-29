"""The README's screenshots, retaken from the shipped app.

Run when Events, Funnel or Retention look different, and commit the PNGs it
writes to ``brand/screenshots/``:

    (cd packages/engine && python -m pytest tests/ui/test_readme_screenshots.py -m shots)

The app is the real one; only the warehouse is a stand-in. It takes the
BigQuery SQL the app generates, transpiles it to DuckDB and runs it on a seeded
synthetic events table, so every number drawn is the app's own SQL over made-up
rows. The entity is a workspace, never a user. Marked ``shots`` and not ``ui``,
so neither the default suite nor CI rewrites the files.
"""

from __future__ import annotations

import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.shots
duckdb = pytest.importorskip("duckdb")
pytest.importorskip("playwright.sync_api")

OUT = Path(__file__).resolve().parents[4] / "brand" / "screenshots"
TABLE = "demo-project.analytics.events"
EVENTS = ("invoice_paid", "member_invited", "report_viewed", "trial_started", "workspace_created")

MAPPING = {
    "kind": "bigquery", "project": "demo-project", "location": "EU", "table": TABLE,
    "entity": "workspace_id", "entity_label": "Workspace", "entity_label_plural": "Workspaces",
    "event_time": "occurred_at", "event_column": "event_name", "event_time_tz": "instant",
    "columns": [{"name": "workspace_id", "type": "STRING"}, {"name": "event_name", "type": "STRING"},
                {"name": "occurred_at", "type": "TIMESTAMP"}, {"name": "plan", "type": "STRING"},
                {"name": "region", "type": "STRING"}],
    "managed_mode": "off", "event_names": list(EVENTS),
}
_LAST_210_DAYS = {"range_mode": "last", "range_n": 210, "range_unit": "day", "include_current": True}
_LAST_90_DAYS = {"range_mode": "last", "range_n": 90, "range_unit": "day", "include_current": True}
FORMS = {
    # Exact: the approximate top-N pick is a BigQuery struct array that DuckDB spells differently.
    "events": {
        "grain": "week", "range_mode": "last", "range_n": 12, "range_unit": "week",
        "include_current": False, "exclude_current": True, "exact": True,
        "series": [{"event": "report_viewed", "measure": "uniques", "filters": []}],
        "breakdown_column": "plan", "breakdowns": [{"breakdown_column": "plan"}],
        "chart_title": "Weekly active workspaces by plan", "chart_title_locked": True,
    },
    "funnel": {
        "funnel_steps": [{"mode": "event", "event": e, "filters": [], "sql": "", "label": ""}
                         for e in ("workspace_created", "trial_started", "invoice_paid")],
        "funnel_window_days": 14, "funnel_no_limit": False, "funnel_range": _LAST_90_DAYS,
        "funnel_chart_title": "Workspace to first invoice", "funnel_chart_title_locked": True,
    },
    "retention": {
        "retention_start": {"mode": "event", "event": "workspace_created", "filters": [], "sql": "",
                            "entry_time": ""},
        "retention_return": {"mode": "event", "event": "report_viewed", "filters": [], "sql": ""},
        "retention_period_days": 30, "retention_n_periods": 5, "retention_cohort_bucket": "month",
        "retention_range": _LAST_210_DAYS,
        "retention_chart_title": "Workspaces still viewing reports, every 30 days",
        "retention_chart_title_locked": True,
    },
}


def _rows(now: datetime) -> list[tuple]:
    """3,150 workspaces over 270 days; paid plans come back more often and pay more."""
    rnd = random.Random(37)
    start = now - timedelta(days=270)
    rows = []
    for w in range(3150):
        ws = f"ws_{w:05d}"
        created = start + timedelta(days=rnd.random() * 268, hours=rnd.random() * 24)
        if rnd.random() > 0.45 + 0.5 * (created - start).days / 270:
            continue
        plan = rnd.choices(("free", "team", "business"), (0.55, 0.32, 0.13))[0]
        region = rnd.choice(("EMEA", "Americas", "APAC"))
        rows.append((ws, "workspace_created", created, plan, region))
        stay = {"free": 0.55, "team": 0.8, "business": 0.9}[plan] ** 0.25
        t = created
        while True:
            t += timedelta(days=rnd.expovariate(1 / (6 if plan == "free" else 3)))
            if t > now or rnd.random() > stay:
                break
            rows.append((ws, "report_viewed", t, plan, region))
            if rnd.random() < 0.3:
                rows.append((ws, "member_invited", t + timedelta(minutes=5), plan, region))
        if plan != "free" or rnd.random() < 0.12:
            paid = created + timedelta(days=rnd.uniform(0.5, 12))
            if paid <= now:
                rows.append((ws, "trial_started", created + timedelta(hours=1), plan, region))
                if rnd.random() < 0.72:
                    rows.append((ws, "invoice_paid", paid, plan, region))
    return rows


class _DuckDBAsBigQuery:
    def __init__(self, con, kind: str):
        self.con, self.dialect = con, kind

    def run(self, sql, dry_run=False, **kw):
        if dry_run:
            return SimpleNamespace(rows=[], bytes_processed=48_000_000, bytes_billed=0, job_id=None)
        import sqlglot

        cur = self.con.cursor()
        cur.execute(";\n".join(sqlglot.transpile(sql, read="bigquery", write="duckdb")))
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
        return SimpleNamespace(rows=rows, bytes_processed=48_000_000, bytes_billed=48_000_000, job_id=None)


@pytest.fixture(scope="module")
def warehouse():
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    project, dataset, table = TABLE.split(".")
    con.execute(f"ATTACH ':memory:' AS \"{project}\"")
    con.execute(f'CREATE SCHEMA "{project}".{dataset}')
    con.execute(f'CREATE TABLE "{project}".{dataset}.{table} (workspace_id VARCHAR, event_name VARCHAR, '
                "occurred_at TIMESTAMPTZ, plan VARCHAR, region VARCHAR)")
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    con.executemany(f'INSERT INTO "{project}".{dataset}.{table} VALUES (?, ?, ?, ?, ?)', _rows(now))
    return con


@pytest.mark.parametrize("screen", list(FORMS))
def test_readme_screenshot(new_page, base_url, warehouse, monkeypatch, screen):
    monkeypatch.setattr("factcat_app.main.connect", lambda kind, **kw: _DuckDBAsBigQuery(warehouse, kind))
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps({**MAPPING, **FORMS[screen]}), encoding="utf-8")
    Path(os.environ["FACTCAT_PREFS"]).write_text(json.dumps({"vocab": "plain", "theme": "light"}),
                                                 encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{base_url}/{screen}")
    page.wait_for_load_state("load")
    page.wait_for_timeout(800)
    with page.expect_response(lambda r: r.url.endswith("/run") and r.request.method == "POST") as ran:
        page.click("#run")
    assert ran.value.json().get("ok"), ran.value.text()[:500]
    page.wait_for_timeout(1500)
    assert page.is_hidden("#chart-empty"), "the chart did not draw"
    OUT.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(OUT / f"{screen}.png"))
    assert errors == []
