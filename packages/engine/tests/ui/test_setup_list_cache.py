"""Setup's picker-list cache in a real browser: each fetched list is posted on its own.

The server merges the cache per list, so a page that posted its whole cache
would let an older copy in one tab drop a list another tab fetched.

Mutations that must fail: post the whole ``catalogLists`` again from
``storeCatalogList`` (``test_each_fetched_list_is_posted_alone``) or from
``resetFollowing`` (``test_a_new_database_drops_the_lists_under_it``).
"""

from __future__ import annotations

import json

import pytest

from .combo import pick
from .test_setup_job_access import SF, _open, every_driver_counts_as_installed  # noqa: F401

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")


def test_each_fetched_list_is_posted_alone(new_page, base_url):
    posted: list[dict] = []

    def record(route):
        body = json.loads(route.request.post_data or "{}")
        if "catalog_lists" in body:
            posted.append(body["catalog_lists"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    s = _open(new_page, base_url, SF, lambda body: {"ok": True, "status": "ok"},
              prepare=lambda page: page.route("**/api/save", record))
    s.page.wait_for_timeout(1500)
    stored = [lists for lists in posted if any(v is not None for v in lists.values())]
    names = sorted(next(iter(lists)) for lists in stored)
    assert "role" in names and "warehouse" in names, posted
    assert all(len(lists) == 1 for lists in stored), posted
    assert s.errors == []


def test_a_new_database_drops_the_lists_under_it(new_page, base_url):
    posted: list[dict] = []

    def record(route):
        body = json.loads(route.request.post_data or "{}")
        if "catalog_lists" in body:
            posted.append(body["catalog_lists"])
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    s = _open(new_page, base_url, SF, lambda body: {"ok": True, "status": "ok"},
              lists={"datasets": ["ANALYTICS", "BILLING"]},
              prepare=lambda page: page.route("**/api/save", record))
    s.page.wait_for_function("() => document.querySelectorAll('#database option[value=\"BILLING\"]').length")
    s.page.wait_for_timeout(500)
    posted.clear()
    pick(s.page, "#database", "BILLING")
    s.page.wait_for_timeout(1000)
    drops = [lists for lists in posted if all(v is None for v in lists.values())]
    assert drops == [{"schema": None, "table_name": None, "_columns": None}], posted
    assert all(len(lists) == 1 for lists in posted if lists not in drops), posted
    assert s.errors == []
