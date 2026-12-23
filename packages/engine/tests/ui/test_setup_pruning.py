"""What Setup says about pruning for layouts beyond "partitioned by the timestamp,
clustered on the event name": a date expression in a Snowflake key, a BigQuery
partition on the entity, and a Snowflake key whose maintenance is off.

The facts are handed to the page as ``/api/layout`` returns them; the page's
own painting turns them into sentences.

Mutations that must fail:

- the date line ignores ``date_cluster``: ``test_a_date_key_skips_blocks[second]``;
- the entity tick ignores ``entity_partition``: ``test_a_partition_on_the_entity_prunes_entity_filters``;
- the maintenance note dropped: ``test_maintenance_off_is_said_under_the_event_name_tick``;
- the old no-key sentence back: ``test_no_key_never_claims_a_key``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

COLUMNS = [{"name": n, "type": t} for n, t in (
    ("account_id", "STRING"), ("event_name", "STRING"), ("occurred_at", "TIMESTAMP"))]
BIGQUERY = {"kind": "bigquery", "project": "proj-a", "location": "EU", "dataset": "analytics",
            "table_name": "events", "table": "proj-a.analytics.events", "entity": "account_id",
            "event_time": "occurred_at", "event_column": "event_name", "event_time_tz": "instant",
            "columns": COLUMNS}
SNOWFLAKE = {**BIGQUERY, "kind": "snowflake", "account": "acme-xy12345", "user": "ANALYST",
             "database": "ANALYTICS", "schema": "MARTS", "table": "ANALYTICS.MARTS.EVENTS",
             "table_name": "EVENTS", "warehouse": "WH", "role": "ANALYST"}

PAINT = """(payload) => {
  layoutPayload = payload;
  paintEventTimeLayout();
  paintClusterNote(payload.cluster);
  const text = (id) => (document.getElementById(id) || {}).innerText || "";
  return {date: text("event-time-layout"), event: text("event-column-layout"), entity: text("entity-layout"),
          table: relationHint(payload.relation), kind: currentKind()};
}"""


def _said(new_page, base_url, mapping, payload) -> dict:
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # A catalogue load the stand-ins answer wrongly is a 500 in the background, not a page error.
    page.on("response", lambda r: errors.append(f"{r.status} {r.url}") if r.status >= 500 else None)
    page.route("**/api/layout*", lambda r: r.fulfill(status=200, content_type="application/json",
                                                     body=json.dumps({"ok": True, **payload})))
    page.goto(base_url + "/setup")
    page.wait_for_load_state("networkidle")
    said = page.evaluate(PAINT, payload)
    assert errors == []
    assert said.pop("kind") == mapping["kind"]
    return {k: " ".join(v.split()) for k, v in said.items()}


def _payload(**extra) -> dict:
    base = {"relation": {"kind": "table", "partition": None, "clustering": []},
            "probe": {"status": "skipped", "verdict": None}, "metadata_verdict": None,
            "grain": None, "partition_avg_bytes": None, "cluster": {"status": "none"},
            "date_cluster": None, "entity_partition": ""}
    return {**base, **extra}


@pytest.mark.parametrize(("pos", "suffix"), [(1, ""), (2, ", second key")], ids=["first", "second"])
def test_a_date_key_skips_blocks(new_page, base_url, pos, suffix):
    keys = ["TO_DATE(occurred_at)", "event_name"] if pos == 1 else ["event_name", "TO_DATE(occurred_at)"]
    cluster = ({"status": "ok", "leading": "event_name", "fields": keys, "entity": "account_id", "entity_pos": 0}
               if pos == 2 else
               {"status": "not_leading", "leading": "TO_DATE(occurred_at)", "fields": keys,
                "entity": "account_id", "entity_pos": 0})
    said = _said(new_page, base_url, SNOWFLAKE, _payload(
        relation={"kind": "table", "partition": None, "clustering": keys},
        date_cluster={"key": "TO_DATE(occurred_at)", "pos": pos}, cluster=cluster))
    assert said["date"] == ("Date filters read less when the query runs, through clustering on TO_DATE(occurred_at)"
                            + suffix + ". The estimate before a run cannot show this.")
    assert said["table"] == "Clustered on " + keys[0] + "."
    if pos == 1:
        assert said["event"] == ("Clustered on TO_DATE(occurred_at) first, then event_name, "
                                 "so event filters do not make a query read less. Charts still work.")
    else:
        assert said["event"].endswith(
            "Event filters read only the events they need (clustered on event_name, then TO_DATE(occurred_at)).")


def test_a_partition_on_the_entity_prunes_entity_filters(new_page, base_url):
    relation = {"kind": "table", "partition": {"field": "account_id"}, "clustering": ["occurred_at"]}
    said = _said(new_page, base_url, BIGQUERY, _payload(
        relation=relation, metadata_verdict="mismatch", probe={"status": "skipped", "verdict": "mismatch"},
        date_cluster={"key": "occurred_at", "pos": 1}, entity_partition="account_id",
        cluster={"status": "not_leading", "leading": "occurred_at", "fields": ["occurred_at"],
                 "entity": "account_id", "entity_pos": 0}))
    assert said["date"] == ("Partitioned by account_id, not occurred_at. Date filters still read less, through "
                            "clustering on occurred_at. The estimate before a run cannot show this.")
    assert said["entity"].endswith("Id filters read only the ids they need (partitioned by account_id).")
    assert "do not make a query read less" not in said["entity"]


def test_a_partition_on_the_entity_is_said_with_no_clustering_at_all(new_page, base_url):
    """Mutation: paint the partition tick only inside the cluster branches -> red."""
    relation = {"kind": "table", "partition": {"field": "account_id"}, "clustering": []}
    mapping = {**BIGQUERY, "event_column": ""}
    said = _said(new_page, base_url, mapping, _payload(
        relation=relation, metadata_verdict="mismatch", probe={"status": "skipped", "verdict": "mismatch"},
        entity_partition="account_id", cluster={"status": "none"}))
    assert said["entity"].endswith("Id filters read only the ids they need (partitioned by account_id).")


def test_a_date_key_explains_an_estimate_that_did_not_drop(new_page, base_url):
    """Mutation: drop the date-key line under the no-prune note -> red."""
    said = _said(new_page, base_url, BIGQUERY, _payload(
        relation={"kind": "view", "partition": None, "clustering": [], "bases": []},
        probe={"status": "ok", "verdict": "no_prune"},
        date_cluster={"key": "occurred_at", "pos": 1}))
    assert said["date"] == ("Date filters did not make the estimate smaller. Charts still work. Date filters read "
                            "less when the query runs, through clustering on occurred_at. The estimate before a "
                            "run cannot show this.")


def test_maintenance_off_is_said_under_the_event_name_tick(new_page, base_url):
    said = _said(new_page, base_url, SNOWFLAKE, _payload(
        relation={"kind": "table", "partition": None, "clustering": ["event_name"]},
        cluster={"status": "ok", "leading": "event_name", "fields": ["event_name"], "entity": "account_id",
                 "entity_pos": 0, "auto_off": True}))
    assert said["event"].endswith("Automatic clustering is off, so this saving shrinks as new events arrive.")


def test_no_key_never_claims_a_key(new_page, base_url):
    said = _said(new_page, base_url, SNOWFLAKE, _payload(
        cluster={"status": "no_key"}))
    assert said["event"].startswith("This table has no clustering key, so event filters usually do not")
    assert "key is set" not in said["event"]


def test_the_page_fingerprints_the_cache_with_the_servers_version(new_page, base_url):
    """A cache entry the page writes must match what the server looks up, or every visit re-asks.

    Mutation: drop `shape` from the page's relationFingerprint -> red.
    """
    from factcat_app.layout import RELATION_SHAPE

    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(BIGQUERY), encoding="utf-8")
    page = new_page(viewport={"width": 1440, "height": 900})
    page.goto(base_url + "/setup")
    page.wait_for_load_state("load")
    shapes = page.evaluate("[relationFingerprint().shape, dateFingerprint().shape, clusterFingerprint().shape]")
    assert shapes == [RELATION_SHAPE] * 3
