"""Setup's job-access gate in a real browser: a denial for the current key blocks autosave.

The probe and the save are intercepted, so no warehouse is asked and the
mapping file is never written; what is asserted is whether the page sends the
save at all.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.ui
pytest.importorskip("playwright.sync_api")

# Longer than the probe debounce plus the save debounce, so a save the gate
# let through has been sent by the time we look.
SETTLE_MS = 1500
# A verdict that returns this leaves the probe unanswered until the test releases it.
HOLD = object()


@pytest.fixture(autouse=True)
def every_driver_counts_as_installed(monkeypatch):
    """Setup only loads a warehouse's pickers when its driver is installed, and these
    tests answer every catalogue call themselves, so no driver is needed to run them."""
    from factcat.warehouses import ADAPTERS

    monkeypatch.setattr("factcat_app.main.extras_status", lambda: {kind: True for kind in ADAPTERS})


def _write_mapping(mapping: dict) -> None:
    # The autouse fixture points FACTCAT_CONFIG at this test's tmp_path.
    Path(os.environ["FACTCAT_CONFIG"]).write_text(json.dumps(mapping), encoding="utf-8")


class SetupPage:
    def __init__(self, page, verdict, lists=None, hold_lists=()):
        self.page = page
        self.verdict = verdict
        self.probes: list[dict] = []
        self.held: list = []
        self.held_lists: list = []
        self.hold_lists = set(hold_lists)
        self.saves: list[dict] = []
        self.errors: list[str] = []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.route("**/api/job_access", self._job_access)
        page.route("**/api/save", self._save)
        # Every catalogue endpoint the page can reach is answered here, never by an adapter.
        served = {"roles": ["ANALYST", "LOADER"], "warehouses": ["WH", "WH2"],
                  "datasets": [], "schemas": [], "tables": [], "columns": [], **(lists or {})}
        for key, items in served.items():
            page.route(f"**/api/{key}", self._list(key, items))

    def _job_access(self, route):
        body = json.loads(route.request.post_data or "{}")
        self.probes.append(body)
        answer = self.verdict(body)
        if answer is HOLD:
            self.held.append(route)
            return
        if answer is None:
            route.abort()
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(answer))

    def _save(self, route):
        body = json.loads(route.request.post_data or "{}")
        # The catalogue cache posts {catalog_lists} on its own; only the form save counts.
        if "kind" in body:
            self.saves.append(body)
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    def _list(self, key, items):
        def answer(route):
            body = json.loads(route.request.post_data or "{}")
            listed = items(body) if callable(items) else items
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True, key: listed}))

        def handler(route):
            if key in self.hold_lists:
                self.held_lists.append(lambda: answer(route))
            else:
                answer(route)
        return handler

    def edit_row_limit(self, value: str) -> None:
        # Not a field the probe reads: the gate alone decides whether this saves.
        self.page.fill("#query_row_limit", value)

    def settle(self, probes: int) -> None:
        # Route handlers run while Playwright waits, so poll with waits, not sleeps.
        waited = 0
        while len(self.probes) < probes and waited < 10_000:
            self.page.wait_for_timeout(100)
            waited += 100
        assert len(self.probes) >= probes, f"expected {probes} job-access probes, saw {len(self.probes)}"
        self.page.wait_for_timeout(SETTLE_MS)


def _open(new_page, base_url, mapping, verdict, lists=None, hold_lists=(), prepare=None) -> SetupPage:
    _write_mapping(mapping)
    page = new_page(viewport={"width": 1440, "height": 900})
    setup = SetupPage(page, verdict, lists, hold_lists)
    if prepare:
        prepare(page)
    page.goto(base_url + "/setup")
    page.wait_for_load_state("load")
    page.wait_for_timeout(300)
    return setup


BQ = {"kind": "bigquery", "project": "proj-a"}
SF = {
    "kind": "snowflake",
    "account": "xy12345",
    "user": "ANALYST_USER",
    "snowflake_auth": "key_pair",
    "private_key_path": "rsa_key.p8",
    "role": "ANALYST",
    "warehouse": "WH",
}


def _bq_by_project(table):
    return lambda body: {"ok": True, "status": table[body.get("project")], "project": body.get("project")}


def test_bigquery_denial_blocks_autosave(new_page, base_url):
    s = _open(new_page, base_url, BQ, _bq_by_project({"proj-a": "denied"}))
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.probes[0]["project"] == "proj-a"
    assert s.saves == [], "a denied billing project must not autosave"
    callout = s.page.locator("#job-access-hint-bq")
    assert callout.is_visible()
    assert "Cannot run queries in proj-a" in callout.inner_text()
    # Mutation: paint the denial as one text node again and these go red.
    assert callout.locator("strong").all_inner_texts() == ["Cannot run queries in proj-a."]
    assert callout.locator("code").all_inner_texts() == ["bigquery.jobs.create"]
    assert "Job User (bigquery.jobs.create) there." in callout.inner_text()
    assert s.errors == []


def test_a_name_in_the_denial_is_painted_as_text_not_markup(new_page, base_url):
    """Mutation: build the callout with innerHTML and this goes red."""
    odd = "<b>proj</b>"
    s = _open(new_page, base_url, BQ, lambda body: {"ok": True, "status": "denied", "project": odd})
    s.edit_row_limit("5000")
    s.settle(probes=1)
    callout = s.page.locator("#job-access-hint-bq")
    assert callout.locator("b").count() == 0
    assert callout.locator("strong").inner_text() == f"Cannot run queries in {odd}."
    assert s.errors == []


def test_new_billing_project_clears_the_denial_once_its_verdict_is_ok(new_page, base_url):
    s = _open(new_page, base_url, BQ, _bq_by_project({"proj-a": "denied", "proj-b": "ok"}))
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.saves == []
    s.page.fill("#project", "proj-b")
    s.settle(probes=2)
    assert s.probes[-1]["project"] == "proj-b"
    assert s.saves, "the new key's ok verdict must let the save through"
    assert s.saves[-1]["project"] == "proj-b"
    assert s.page.locator("#job-access-hint-bq").is_hidden()
    assert s.errors == []


def test_an_ok_verdict_for_another_key_does_not_count(new_page, base_url):
    s = _open(new_page, base_url, BQ, _bq_by_project({"proj-a": "ok", "proj-b": "denied"}))
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.saves, "proj-a may run jobs, so the edit saves"
    saved = len(s.saves)
    # Changed with no input event, as a catalogue fill or prefill does: the
    # stored verdict is about proj-a and must not wave proj-b's save through.
    s.page.evaluate("document.getElementById('project').value = 'proj-b'")
    s.edit_row_limit("6000")
    s.settle(probes=2)
    assert s.probes[-1]["project"] == "proj-b"
    assert len(s.saves) == saved, "a save went out on proj-a's verdict for proj-b"
    assert s.errors == []


def test_snowflake_denial_on_role_and_warehouse_blocks_autosave(new_page, base_url):
    def verdict(body):
        return {"ok": True, "status": "denied", "role": body.get("role"), "warehouse": body.get("warehouse")}

    s = _open(new_page, base_url, SF, verdict)
    s.edit_row_limit("5000")
    s.settle(probes=1)
    probe = s.probes[0]
    assert (probe["kind"], probe["role"], probe["warehouse"]) == ("snowflake", "ANALYST", "WH")
    assert s.saves == [], "a role with no USAGE on the warehouse must not autosave"
    callout = s.page.locator("#job-access-hint-sf")
    assert callout.is_visible()
    assert "ANALYST has no USAGE on WH" in callout.inner_text()
    # The same chrome as BigQuery's: the refusal in bold, the privilege as code.
    assert callout.locator("strong").all_inner_texts() == [
        "ANALYST has no USAGE on WH, so it cannot run queries there."
    ]
    assert callout.locator("code").all_inner_texts() == ["USAGE", "USAGE"]
    assert s.errors == []


@pytest.mark.parametrize(
    "answer",
    [{"ok": False, "error": "token expired"}, {"ok": True, "status": "error", "error": "token expired"}, None],
    ids=["route-error", "probe-error", "no-answer"],
)
def test_a_check_that_could_not_run_says_so_and_saves(new_page, base_url, answer):
    s = _open(new_page, base_url, BQ, lambda body: answer)
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.saves, "only a definite denial blocks; a failed check must save"
    callout = s.page.locator("#job-access-hint-bq")
    assert callout.is_visible()
    assert "Could not check whether this login can run queries" in callout.inner_text()
    assert callout.locator("strong, code").count() == 0
    assert s.errors == []


# --- a name saved bare before case-sensitive names were listed quoted ----------

FIELDS = [("warehouse", "warehouses", "WH"), ("role", "roles", "ANALYST")]


def _ok(body):
    return {"ok": True, "status": "ok", "role": body.get("role"), "warehouse": body.get("warehouse")}


def _options(s, field):
    return s.page.locator(f"#{field} option").evaluate_all("els => els.map(e => e.value).filter(Boolean)")


@pytest.mark.parametrize(("field", "endpoint", "other"), FIELDS, ids=["warehouse", "role"])
@pytest.mark.parametrize(
    ("listed", "ends_on"),
    [(["OTHER", '"my_x"'], '"my_x"'), (["MY_X", '"my_x"', "OTHER"], "MY_X")],
    ids=["quoted-twin", "upper-twin-wins"],
)
def test_a_saved_bare_name_ends_on_the_option_it_ran_as(new_page, base_url, field, endpoint, other, listed, ends_on):
    """Mutation: drop either branch of carriedPick and its case goes red (the select blanks)."""
    s = _open(new_page, base_url, {**SF, field: "my_x"}, _ok, {endpoint: listed})
    s.page.wait_for_function(f"document.querySelectorAll('#{field} option').length > 2")
    assert s.page.input_value(f"#{field}") == ends_on
    assert _options(s, field) == listed, "an identifier list is painted in the order it was sent"
    assert s.saves == [], "carrying a pick over is not a save"
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.probes[-1][field] == ends_on, "the carried pick is probed like any other"
    assert s.saves and s.saves[-1][field] == ends_on
    assert s.errors == []


@pytest.mark.parametrize(("field", "endpoint", "other"), FIELDS, ids=["warehouse", "role"])
def test_a_saved_name_the_list_lacks_stays_and_is_not_overwritten(new_page, base_url, field, endpoint, other):
    """Mutation: drop the kept option and an unrelated edit saves the field blank."""
    s = _open(new_page, base_url, {**SF, field: "gone_x"}, _ok, {endpoint: ["OTHER", '"Else"']})
    s.page.wait_for_function(f"document.querySelectorAll('#{field} option').length > 2")
    assert s.page.input_value(f"#{field}") == "gone_x"
    assert _options(s, field) == ["OTHER", '"Else"', "gone_x"]
    s.edit_row_limit("5000")
    s.settle(probes=1)
    assert s.saves and s.saves[-1][field] == "gone_x"
    # The same list again for the same connection changes nothing, so the name stays.
    s.page.click(f'.catalog-refresh[data-catalog="{field}"]')
    s.page.wait_for_timeout(500)
    assert s.page.input_value(f"#{field}") == "gone_x"
    assert s.errors == []


def test_a_name_with_markup_and_a_quote_is_text_in_the_option_and_the_callout(new_page, base_url):
    """Mutation: build the option or the callout from markup and this goes red."""
    odd = '"a<b>&amp;""c"'

    def denied(body):
        return {"ok": True, "status": "denied", "role": body.get("role"), "warehouse": body.get("warehouse")}

    s = _open(new_page, base_url, {**SF, "warehouse": odd}, denied, {"warehouses": ["WH", odd]})
    s.page.wait_for_function("document.querySelectorAll('#warehouse option').length > 2")
    assert s.page.input_value("#warehouse") == odd
    assert s.page.locator("#warehouse option:checked").inner_text() == odd
    s.edit_row_limit("5000")
    s.settle(probes=1)
    callout = s.page.locator("#job-access-hint-sf")
    assert callout.locator("b").count() == 0
    assert callout.locator("strong").inner_text() == f"ANALYST has no USAGE on {odd}, so it cannot run queries there."
    assert s.saves == []
    assert s.errors == []


# --- an answer that arrives after the form has moved on ---------------------------


def _release(s, answer):
    s.held.pop(0).fulfill(status=200, content_type="application/json", body=json.dumps(answer))


def test_a_late_denial_for_the_saved_name_is_not_painted_beside_the_carried_pick(new_page, base_url):
    """The load-time probe asks about the saved bare name; the list arrives and the pick is
    carried before it answers. Mutation: stop asking again after a carry and this goes red."""
    def verdict(body):
        if body.get("warehouse") == "my_wh":
            return HOLD
        return _ok(body)

    s = _open(new_page, base_url, {**SF, "warehouse": "my_wh"}, verdict,
              {"warehouses": ["COMPUTE_WH", '"Mixed Case"', '"my_wh"']})
    s.page.wait_for_function("document.getElementById('warehouse').value === '\\\"my_wh\\\"'")
    assert [p["warehouse"] for p in s.probes] == ["my_wh"] and len(s.held) == 1
    _release(s, {"ok": True, "status": "denied", "role": "ANALYST", "warehouse": "my_wh"})
    s.settle(probes=2)
    assert s.probes[-1]["warehouse"] == '"my_wh"', "the carried pick is asked about without an edit"
    callout = s.page.locator("#job-access-hint-sf")
    assert callout.is_hidden(), callout.inner_text()
    assert s.errors == []


def test_a_late_answer_for_a_key_the_form_has_left_is_never_painted(new_page, base_url):
    """Mutation: paint whatever answer arrives, without checking its key, and this goes red."""
    def verdict(body):
        if body.get("project") == "proj-a":
            return HOLD
        return {"ok": True, "status": "ok", "project": body.get("project")}

    s = _open(new_page, base_url, BQ, verdict)
    s.settle(probes=1)
    # Changed with no event, so nothing has asked about proj-b when proj-a's answer lands.
    s.page.evaluate("document.getElementById('project').value = 'proj-b'")
    # The save gate takes a stale paint down within the same task, so no frame or
    # observer would see it: record what the page is asked to paint instead.
    s.page.evaluate(
        """() => {
          window.fcPainted = [];
          const paint = window.paintJobAccess;
          window.paintJobAccess = (data) => { if (data) window.fcPainted.push(data.project); return paint(data); };
        }"""
    )
    _release(s, {"ok": True, "status": "denied", "project": "proj-a"})
    s.settle(probes=2)
    assert s.probes[-1]["project"] == "proj-b"
    assert "proj-a" not in s.page.evaluate("window.fcPainted"), "an answer about proj-a was painted for proj-b"
    callout = s.page.locator("#job-access-hint-bq")
    assert callout.is_hidden(), callout.inner_text()
    assert s.errors == []


def test_a_denial_already_shown_comes_down_when_the_pick_is_carried(new_page, base_url):
    """The other order: the saved bare name is denied first, then the list arrives.
    Mutation: stop asking again after a carry and the old denial stays up."""
    def verdict(body):
        status = "ok" if body.get("warehouse") == '"my_wh"' else "denied"
        return {"ok": True, "status": status, "role": body.get("role"), "warehouse": body.get("warehouse")}

    s = _open(new_page, base_url, {**SF, "warehouse": "my_wh"}, verdict,
              {"warehouses": ["COMPUTE_WH", '"my_wh"']}, hold_lists={"warehouses"})
    s.settle(probes=1)
    callout = s.page.locator("#job-access-hint-sf")
    assert "has no USAGE on my_wh," in callout.inner_text()
    assert len(s.held_lists) == 1
    s.held_lists.pop()()
    s.settle(probes=2)
    assert s.page.input_value("#warehouse") == '"my_wh"'
    assert s.probes[-1]["warehouse"] == '"my_wh"'
    assert callout.is_hidden(), callout.inner_text()
    assert s.errors == []


# --- only the saved name is kept, and only while the connection is the one it was saved for ---


def test_an_account_switch_does_not_keep_the_old_role_and_warehouse(new_page, base_url):
    """Mutation: keep an unlisted value on every refill and the new account is probed,
    and saved, with the old account's names."""
    def by_account(old, new):
        return lambda body: old if body.get("account") == SF["account"] else new

    s = _open(new_page, base_url, SF, _ok, {
        "roles": by_account(["ANALYST", "LOADER"], ["NEW_ROLE"]),
        "warehouses": by_account(["WH", "WH2"], ["NEW_WH"]),
    })
    s.settle(probes=1)
    assert (s.page.input_value("#role"), s.page.input_value("#warehouse")) == ("ANALYST", "WH")
    s.page.fill("#account", "ab67890")
    s.page.wait_for_function("document.querySelector('#warehouse option[value=NEW_WH]') !== null")
    s.page.wait_for_function("document.querySelector('#role option[value=NEW_ROLE]') !== null")
    s.page.wait_for_timeout(SETTLE_MS)
    assert (s.page.input_value("#role"), s.page.input_value("#warehouse")) == ("", "")
    assert _options(s, "role") == ["NEW_ROLE"] and _options(s, "warehouse") == ["NEW_WH"]
    for body in s.probes + s.saves:
        if body.get("account") == "ab67890":
            assert not body.get("role") and not body.get("warehouse"), body
    assert s.errors == []


def test_a_picked_warehouse_that_leaves_the_list_blanks_on_refresh(new_page, base_url):
    """Mutation: keep an unlisted value on every refill and the dropped warehouse stays
    selected under the verdict it earned while it existed."""
    listed = [["WH", "WH2"]]
    s = _open(new_page, base_url, SF, _ok, {"warehouses": lambda body: listed[0]})
    s.settle(probes=1)
    assert s.page.input_value("#warehouse") == "WH"
    listed[0] = ["WH2"]
    s.page.click('.catalog-refresh[data-catalog="warehouse"]')
    s.page.wait_for_function("document.querySelector('#warehouse option[value=WH]') === null")
    assert s.page.input_value("#warehouse") == ""
    assert _options(s, "warehouse") == ["WH2"]
    assert s.errors == []


@pytest.mark.parametrize("edit", ["account", "user", "private_key_path"])
def test_a_kept_saved_name_goes_when_the_connection_changes(new_page, base_url, edit):
    """A name kept because it was saved is the old connection's. Mutation: stop
    forgetting it on a connection edit and it is probed against the new one."""
    s = _open(new_page, base_url, {**SF, "warehouse": "gone_x"}, _ok, {"warehouses": ["OTHER"]})
    s.page.wait_for_function("document.querySelectorAll('#warehouse option').length > 2")
    assert s.page.input_value("#warehouse") == "gone_x"
    s.settle(probes=1)  # the load-time probe and save, which rightly carry the saved name
    s.page.fill(f"#{edit}", "changed")
    s.page.wait_for_timeout(SETTLE_MS)
    assert s.page.input_value("#warehouse") == ""
    assert _options(s, "warehouse") == ["OTHER"]
    after = [body for body in s.probes + s.saves if body.get(edit) == "changed"]
    assert all(not body.get("warehouse") for body in after), "the old name left with the old connection"
    assert s.errors == []
