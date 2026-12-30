"""Setup refuses a billing project (or role + warehouse) that cannot run jobs."""

from __future__ import annotations

import json

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import AdapterError
from factcat.warehouses import bigquery as bq
from factcat.warehouses.bigquery import JOBS_CREATE, partition_avg_bytes
from factcat_app import main as main_mod
from factcat_app.layout import (
    _partition_avg,
    is_job_denial,
    job_access_from_form,
    job_access_key,
)
from factcat_app.main import app

DENIED = "Access Denied: Project p: User does not have bigquery.jobs.create permission in project p."


def _bq(**extra):
    return {"kind": "bigquery", "project": "p", "location": "EU", **extra}


# --- the IAM helper ---------------------------------------------------------


@pytest.fixture()
def google_stack(monkeypatch):
    bigquery = MagicMock()
    client = MagicMock()
    bigquery.Client.return_value = client
    monkeypatch.setattr(
        "factcat.warehouses.bigquery._load_google",
        lambda: (bigquery, MagicMock()),
    )
    return SimpleNamespace(bigquery=bigquery, client=client)


def _http_reply(status=200, body=None):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = body or {}
    return resp


def test_project_iam_returns_the_granted_permissions(google_stack):
    google_stack.client._http.post.return_value = _http_reply(
        body={"permissions": [JOBS_CREATE]}
    )
    assert bq.test_project_iam(project="jobs-proj") == [JOBS_CREATE]
    url = google_stack.client._http.post.call_args.args[0]
    assert url.endswith("/projects/jobs-proj:testIamPermissions")
    assert google_stack.client._http.post.call_args.kwargs["json"] == {
        "permissions": [JOBS_CREATE]
    }
    google_stack.client.query.assert_not_called()  # IAM, never a job


def test_project_iam_missing_permission_is_an_empty_grant(google_stack):
    google_stack.client._http.post.return_value = _http_reply(body={})
    assert bq.test_project_iam(project="data-proj") == []


def test_project_iam_http_failure_names_the_failure(google_stack):
    google_stack.client._http.post.return_value = _http_reply(
        status=403, body={"error": {"message": "API not enabled"}}
    )
    with pytest.raises(AdapterError, match="HTTP 403.*API not enabled"):
        bq.test_project_iam(project="p")


def test_project_iam_without_the_client_session_raises_for_the_dry_run_fallback(google_stack):
    google_stack.client._http = None
    with pytest.raises(AdapterError, match="could not check project permissions"):
        bq.test_project_iam(project="p")


# --- the verdict ------------------------------------------------------------


def test_denied_when_jobs_create_is_not_granted(monkeypatch):
    monkeypatch.setattr("factcat_app.layout.test_project_iam", lambda **kw: [])
    out = job_access_from_form(_bq(data_project="data-proj"))
    assert out["status"] == "denied"
    assert out["project"] == "p" and out["data_project"] == "data-proj"


def test_ok_when_jobs_create_is_granted(monkeypatch):
    monkeypatch.setattr(
        "factcat_app.layout.test_project_iam", lambda **kw: [JOBS_CREATE]
    )
    out = job_access_from_form(_bq(data_project="p"))
    assert out["status"] == "ok"
    assert "data_project" not in out  # same project: nothing to name twice


def test_blank_billing_project_is_skipped():
    assert job_access_from_form({"kind": "bigquery"})["status"] == "skipped"


def test_iam_unavailable_falls_back_to_a_free_dry_run(monkeypatch):
    def no_iam(**kw):
        raise AdapterError("could not check permissions on p (HTTP 403): API not enabled")

    seen = {}

    def dry(**kw):
        seen.update(kw)
        return {"bytes_processed": 0, "referenced_tables": []}

    monkeypatch.setattr("factcat_app.layout.test_project_iam", no_iam)
    monkeypatch.setattr("factcat_app.layout.dry_run_scan", dry)
    out = job_access_from_form(_bq())
    assert out["status"] == "ok" and out["via"] == "dry_run"
    assert seen["sql"] == "SELECT 1" and seen["project"] == "p"


def test_iam_unavailable_and_dry_run_denied_is_denied(monkeypatch):
    def no_iam(**kw):
        raise AdapterError("API not enabled")

    def dry(**kw):
        raise AdapterError(DENIED)

    monkeypatch.setattr("factcat_app.layout.test_project_iam", no_iam)
    monkeypatch.setattr("factcat_app.layout.dry_run_scan", dry)
    assert job_access_from_form(_bq())["status"] == "denied"


def test_a_failed_check_is_an_error_not_a_silent_pass(monkeypatch):
    def no_iam(**kw):
        raise AdapterError("API not enabled")

    def dry(**kw):
        raise AdapterError("connection reset")

    monkeypatch.setattr("factcat_app.layout.test_project_iam", no_iam)
    monkeypatch.setattr("factcat_app.layout.dry_run_scan", dry)
    out = job_access_from_form(_bq())
    assert out["status"] == "error" and "API not enabled" in out["error"]


def test_snowflake_driver_failure_is_a_failure_to_check_not_a_denial(monkeypatch):
    """A bad key, a network failure or an account typo is not a missing grant.

    As on BigQuery, a check that cannot run is ``error`` and does not block
    saving; only a session that comes up without the warehouse is ``denied``.

    Mutation: map every ``AdapterError`` to ``denied`` again; this goes red.
    """
    def broken(**kw):
        raise AdapterError("250001: Failed to connect: JWT token is invalid.")

    monkeypatch.setattr("factcat_app.layout.can_run_statement", broken)
    form = {"kind": "snowflake", "account": "xy12345", "user": "U", "warehouse": "WH", "role": "R"}
    out = job_access_from_form(form)
    assert out["status"] == "error" and "JWT" in out["error"]
    assert out["warehouse"] == "WH" and out["role"] == "R"
    monkeypatch.setattr(
        "factcat_app.layout.can_run_statement",
        lambda **kw: {"role": "R", "warehouse": "WH"},
    )
    assert job_access_from_form(form)["status"] == "ok"


def test_snowflake_driver_failure_does_not_block_save(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    body = {"kind": "snowflake", "account": "xy", "user": "U", "role": "R", "warehouse": "WH"}

    def broken(**kw):
        raise AdapterError("could not connect")

    monkeypatch.setattr("factcat_app.layout.can_run_statement", broken)
    assert client.post("/api/job_access", json=body).json()["status"] == "error"
    assert client.post("/api/save", json=body).json()["ok"] is True


def test_snowflake_role_without_warehouse_usage_is_denied_end_to_end(monkeypatch, tmp_path):
    """The real probe, a stubbed driver: the session binds no warehouse.

    The connection and ``CURRENT_ROLE()`` succeed, as they do on Snowflake
    for a role with no USAGE on the warehouse; Setup must still say denied.
    """
    key = tmp_path / "rsa_key.p8"
    key.write_text("-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n", encoding="utf-8")
    cur = MagicMock()
    cur.description = [("FC_ROLE",), ("FC_WH",)]
    cur.fetchall.return_value = [("R", None)]
    connector = MagicMock()
    connector.connect.return_value.cursor.return_value = cur
    monkeypatch.setattr("factcat.warehouses.snowflake._load_snowflake", lambda: connector)
    form = {
        "kind": "snowflake",
        "account": "xy12345",
        "user": "U",
        "warehouse": "WH",
        "role": "R",
        "private_key_path": str(key),
    }
    out = job_access_from_form(form)
    assert out["status"] == "denied" and out["reason"] == "no_usage"
    assert "no USAGE on warehouse WH" in out["error"]
    cur.fetchall.return_value = [("R", "WH")]
    assert job_access_from_form(form)["status"] == "ok"


def test_snowflake_without_a_warehouse_is_skipped():
    form = {"kind": "snowflake", "account": "xy12345", "user": "U"}
    assert job_access_from_form(form)["status"] == "skipped"


def test_job_denial_is_told_apart_from_a_missing_table():
    assert is_job_denial(AdapterError(DENIED))
    assert not is_job_denial(AdapterError("Not found: Table p:d.t"))


# A table-read 403 from a query job, as google-cloud-bigquery words it.
TABLE_READ_403 = (
    "403 Access Denied: Table data-proj:region-eu.INFORMATION_SCHEMA.PARTITIONS: "
    "User does not have permission to query table "
    "data-proj:region-eu.INFORMATION_SCHEMA.PARTITIONS.\n\n"
    "Location: EU\nJob ID: abc123"
)


def test_a_table_read_denial_from_a_job_is_not_a_job_denial():
    """Mutation: match "access denied" plus "job" again and this goes red."""
    assert not is_job_denial(AdapterError(TABLE_READ_403))


def _wrapped(cause, message=None):
    """An AdapterError as the adapter raises it: the client's error is the cause."""
    try:
        raise AdapterError(str(cause) if message is None else message) from cause
    except AdapterError as exc:
        return exc


def _google(status, message, reason):
    """The client's real exception class, so the shape under test is the driver's."""
    gexc = pytest.importorskip("google.api_core.exceptions")

    kind = {403: gexc.Forbidden, 404: gexc.NotFound, 400: gexc.BadRequest}[status]
    errors = [{"message": message, "domain": "global", "reason": reason}] if reason else []
    return kind(message, errors=errors)


def test_job_denial_is_read_from_the_clients_own_error():
    """The adapter may reword its message; the 403 and its reason are still attached.

    Mutation: return to matching the wrapped message only and this goes red.
    """
    denied = _google(403, DENIED, "accessDenied")
    assert is_job_denial(_wrapped(denied))
    assert is_job_denial(_wrapped(denied, "BigQuery refused the job"))


@pytest.mark.parametrize(
    "shape",
    [
        (404, "Not found: Project p (needed for bigquery.jobs.create)", "notFound"),
        (400, "Invalid value near bigquery.jobs.create", "invalidQuery"),
        (403, "Quota exceeded for bigquery.jobs.create calls", "rateLimitExceeded"),
        (404, "Not found: Project p (needed for bigquery.jobs.create)", None),
    ],
    ids=["not-found", "bad-request", "403-other-reason", "status-with-no-reason"],
)
def test_a_typed_error_that_is_not_an_access_denial_is_not_a_job_denial(shape):
    """Mutation: drop the status or the reason check and one of these goes red."""
    assert not is_job_denial(_wrapped(_google(*shape)))


def test_a_typed_table_read_denial_is_not_a_job_denial():
    """Same status and reason as a refused job; only the permission name differs."""
    assert not is_job_denial(_wrapped(_google(403, TABLE_READ_403, "accessDenied")))


def test_job_denial_falls_back_to_the_message_without_a_typed_cause():
    """Mutation: require a typed cause and this goes red."""
    assert is_job_denial(AdapterError(DENIED))
    assert is_job_denial(_wrapped(RuntimeError("boom"), DENIED))
    assert not is_job_denial(_wrapped(RuntimeError("boom"), TABLE_READ_403))

    class Other(Exception):
        def code(self):  # a status method, as some drivers have, is not an HTTP status
            return "PERMISSION_DENIED"

    assert is_job_denial(_wrapped(Other("boom"), DENIED))


def test_dry_run_fallback_reads_a_real_shaped_denial_through_the_adapter(google_stack, monkeypatch):
    """The unmocked wrap path: the client raises, the adapter wraps, Setup says denied."""
    google_stack.client.query.side_effect = _google(403, DENIED, "accessDenied")
    google_stack.client._http = None  # the IAM route is unavailable, so the dry run answers
    out = job_access_from_form(_bq())
    assert out["status"] == "denied"
    google_stack.client.query.side_effect = _google(403, TABLE_READ_403, "accessDenied")
    assert job_access_from_form(_bq())["status"] == "error"


def test_a_new_kind_is_skipped_not_probed_as_bigquery(monkeypatch):
    """A kind added to ADAPTERS later gets no verdict until it has its own probe."""
    monkeypatch.setattr("factcat_app.layout.form_kind", lambda form: "duckdb")
    assert job_access_from_form({"kind": "duckdb", "project": "p"})["status"] == "skipped"


# --- Save gate (server side) -------------------------------------------------


def _client(monkeypatch, tmp_path):
    monkeypatch.setenv("FACTCAT_CONFIG", str(tmp_path / "cfg.json"))
    main_mod._JOB_VERDICTS.clear()
    return TestClient(app)


def test_denied_billing_project_cannot_be_saved(monkeypatch, tmp_path):
    """Mutation: drop the _job_refusal call in api_save and this goes red."""
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": "p"})
    body = {"kind": "bigquery", "project": "p", "dataset": "d"}
    probe = client.post("/api/job_access", json=body).json()
    assert probe["ok"] and probe["status"] == "denied"
    res = client.post("/api/save", json=body).json()
    assert res["ok"] is False
    assert "cannot run queries in p" in res["error"]
    assert not (tmp_path / "cfg.json").exists()


@pytest.mark.parametrize("body, verdict, says", [
    ({"kind": "bigquery", "project": "p"}, {"project": "p"}, "This login cannot run queries in p."),
    ({"kind": "bigquery"}, {}, "This login cannot run queries in this project."),
    ({"kind": "snowflake", "role": "R", "warehouse": "WH"}, {"role": "R", "warehouse": "WH"},
     "R has no USAGE on WH, so it cannot run queries there."),
    ({"kind": "snowflake", "warehouse": "WH"}, {"role": "", "warehouse": "WH"},
     "The default role has no USAGE on WH, so it cannot run queries there."),
], ids=("bigquery", "bigquery-no-project", "snowflake", "snowflake-no-role"))
def test_the_refusal_gives_the_reason_and_nothing_about_what_was_saved(monkeypatch, tmp_path, body, verdict, says):
    """An earlier change may have been saved, and Setup also saves by itself: any word on that can be untrue."""
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", **verdict})
    client.post("/api/job_access", json=body)
    assert client.post("/api/save", json=body).json()["error"] == says


def test_a_grant_clears_the_refusal_without_a_restart(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    body = {"kind": "bigquery", "project": "p", "dataset": "d"}
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": "p"})
    client.post("/api/job_access", json=body)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "ok", "project": "p"})
    assert client.post("/api/save", json=body).json()["ok"] is True
    assert (tmp_path / "cfg.json").exists()


def test_an_unprobed_mapping_still_saves(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    assert client.post("/api/save", json={"kind": "bigquery", "project": "p"}).json()["ok"]


def test_a_denial_for_one_project_does_not_block_another(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": form["project"]})
    client.post("/api/job_access", json={"kind": "bigquery", "project": "bad"})
    assert client.post("/api/save", json={"kind": "bigquery", "project": "good"}).json()["ok"]


def test_a_check_that_errors_does_not_block_saving(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "error", "error": "x"})
    client.post("/api/job_access", json={"kind": "bigquery", "project": "p"})
    assert client.post("/api/save", json={"kind": "bigquery", "project": "p"}).json()["ok"]


def test_the_verdict_table_is_bounded_and_keeps_the_newest(monkeypatch, tmp_path):
    """Every project typed into Setup is a key. Mutation: stop evicting, or evict
    the newest instead of the oldest, and this goes red."""
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": form["project"]})
    cap = main_mod._JOB_VERDICTS_MAX
    for i in range(cap * 3):
        client.post("/api/job_access", json={"kind": "bigquery", "project": f"p{i}"})
        assert len(main_mod._JOB_VERDICTS) <= cap
    assert len(main_mod._JOB_VERDICTS) == cap
    newest = {"kind": "bigquery", "project": f"p{cap * 3 - 1}"}
    assert main_mod._JOB_VERDICTS[job_access_key(newest)] == "denied"
    assert job_access_key({"kind": "bigquery", "project": "p0"}) not in main_mod._JOB_VERDICTS
    res = client.post("/api/save", json=newest).json()
    assert res["ok"] is False and "cannot run queries" in res["error"]


def test_asking_about_a_key_again_keeps_it_from_being_evicted(monkeypatch, tmp_path):
    """Oldest means least recently asked, so the project in use outlives a run of typos.
    Mutation: leave a re-asked key at its old place in the table and this goes red."""
    client = _client(monkeypatch, tmp_path)
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": form["project"]})
    cap = main_mod._JOB_VERDICTS_MAX
    kept = {"kind": "bigquery", "project": "kept"}
    client.post("/api/job_access", json=kept)
    for i in range(cap - 1):
        client.post("/api/job_access", json={"kind": "bigquery", "project": f"p{i}"})
    client.post("/api/job_access", json=kept)
    client.post("/api/job_access", json={"kind": "bigquery", "project": "one-more"})
    assert main_mod._JOB_VERDICTS.get(job_access_key(kept)) == "denied"
    assert client.post("/api/save", json=kept).json()["ok"] is False


def test_a_refetched_picker_list_is_written_while_the_mapping_is_denied(monkeypatch, tmp_path):
    """The list cache is not the mapping. Mutation: put a cache-only post through the
    job gate again and the refetched list never reaches the file."""
    client = _client(monkeypatch, tmp_path)
    body = {"kind": "snowflake", "account": "xy", "user": "U", "role": "R", "warehouse": "my_wh"}
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "ok"})
    assert client.post("/api/save", json=body).json()["ok"] is True
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "role": "R", "warehouse": "my_wh"})
    client.post("/api/job_access", json=body)
    lists = {"warehouse": {"scope": "xy/U", "items": ["COMPUTE_WH", '"my_wh"']}}
    assert client.post("/api/save", json={"catalog_lists": lists}).json()["ok"] is True
    stored = json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))
    assert stored["catalog_lists"] == lists and stored["warehouse"] == "my_wh"
    # Anything beyond the cache is still a mapping save, and still refused.
    for more in ({"database": "DB"}, {"catalog_lists": {}, "database": "DB"}):
        assert client.post("/api/save", json=more).json()["ok"] is False
    assert json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8")).get("database") != "DB"


def test_a_folded_pane_is_kept_without_asking_the_warehouse(monkeypatch, tmp_path):
    """Events' layout is not the mapping. Mutation: put a layout-only post through
    the job gate again and the fold is refused after a fresh probe."""
    client = _client(monkeypatch, tmp_path)
    body = {"kind": "bigquery", "project": "p", "dataset": "d"}
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "ok"})
    assert client.post("/api/save", json=body).json()["ok"] is True
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "project": "p"})
    client.post("/api/job_access", json=body)
    probes = []
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: probes.append(1) or {"status": "denied", "project": "p"})
    for patch in ({"pane_sql_open": False}, {"layout_config_collapsed": True}, {"layout_chart_px": 300},
                  {"layout_config_side": "right"}):
        assert client.post("/api/save", json=patch).json()["ok"] is True
    assert probes == []
    stored = json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))
    assert stored["pane_sql_open"] is False and stored["layout_config_collapsed"] is True
    # A layout key beside a mapping key is still a mapping save, and still refused.
    assert client.post("/api/save", json={"pane_sql_open": True, "dataset": "x"}).json()["ok"] is False


def test_snowflake_denial_blocks_save_with_role_and_warehouse_named(monkeypatch, tmp_path):
    client = _client(monkeypatch, tmp_path)
    body = {"kind": "snowflake", "account": "xy", "user": "U", "role": "R", "warehouse": "WH"}
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "denied", "role": "R", "warehouse": "WH"})
    client.post("/api/job_access", json=body)
    res = client.post("/api/save", json=body).json()
    assert res["ok"] is False and "R has no USAGE on WH, so it cannot run queries there." in res["error"]


def test_snowflake_denial_blocks_a_save_whose_role_and_warehouse_were_disabled(monkeypatch, tmp_path):
    """A catalogue load disables Role and Warehouse, so the autosave form omits them while
    the stored mapping keeps them. Mutation: judge the raw form in _job_refusal and this goes red."""
    client = _client(monkeypatch, tmp_path)
    full = {"kind": "snowflake", "account": "xy", "user": "U", "role": "R", "warehouse": "WH"}
    monkeypatch.setattr(main_mod, "job_access_from_form", lambda form: {"status": "ok"})
    assert client.post("/api/save", json=full).json()["ok"] is True
    asked: list[tuple] = []

    def denied(form):
        asked.append((form.get("role"), form.get("warehouse")))
        return {"status": "denied", "role": "R", "warehouse": "WH"}

    monkeypatch.setattr(main_mod, "job_access_from_form", denied)
    client.post("/api/job_access", json=full)
    partial = {k: v for k, v in full.items() if k not in ("role", "warehouse")}
    partial["database"] = "DB"
    res = client.post("/api/save", json=partial).json()
    assert res["ok"] is False and "R has no USAGE on WH" in res["error"]
    assert asked == [("R", "WH"), ("R", "WH")]  # the save's re-check asks about the stored target
    assert json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8")).get("database") != "DB"


def test_a_quoted_warehouse_pick_is_saved_probed_and_run_under_one_spelling(monkeypatch, tmp_path):
    """A case-sensitive warehouse is offered quoted; dropping the quotes anywhere
    between the picker, the probe, the file and the run names another warehouse."""
    from factcat_app.catalog import sf_auth
    from factcat_app.query import connection_from_form

    client = _client(monkeypatch, tmp_path)
    pick = '"my_wh"'
    body = {"kind": "snowflake", "account": "xy", "user": "U", "role": "R", "warehouse": pick}
    probed: list[str] = []

    def verdict(form):
        probed.append(sf_auth(form)["warehouse"])
        return {"status": "ok", "role": "R", "warehouse": "my_wh"}

    monkeypatch.setattr(main_mod, "job_access_from_form", verdict)
    client.post("/api/job_access", json=body)
    assert client.post("/api/save", json=body).json()["ok"] is True
    stored = json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))
    assert stored["warehouse"] == pick
    assert probed == [pick]
    assert connection_from_form(stored)["warehouse"] == pick
    assert job_access_key(stored) != job_access_key({**stored, "warehouse": "my_wh"})


def test_a_quoted_role_pick_is_saved_probed_and_run_under_one_spelling(monkeypatch, tmp_path):
    """The role's counterpart of the warehouse case above."""
    from factcat_app.catalog import sf_auth
    from factcat_app.query import connection_from_form

    client = _client(monkeypatch, tmp_path)
    pick = '"analyst"'
    body = {"kind": "snowflake", "account": "xy", "user": "U", "role": pick, "warehouse": "WH"}
    probed: list[str] = []

    def verdict(form):
        probed.append(sf_auth(form)["role"])
        return {"status": "ok", "role": "analyst", "warehouse": "WH"}

    monkeypatch.setattr(main_mod, "job_access_from_form", verdict)
    client.post("/api/job_access", json=body)
    assert client.post("/api/save", json=body).json()["ok"] is True
    stored = json.loads((tmp_path / "cfg.json").read_text(encoding="utf-8"))
    assert stored["role"] == pick
    assert probed == [pick]
    assert connection_from_form(stored)["role"] == pick
    assert job_access_key(stored) != job_access_key({**stored, "role": "analyst"})


def test_key_separates_billing_projects_and_credentials():
    assert job_access_key(_bq()) != job_access_key(_bq(project="q"))
    assert job_access_key(_bq()) != job_access_key(_bq(credentials="k.json"))
    assert job_access_key(_bq(data_project="x")) == job_access_key(_bq())  # data project is not billed
    sf = {"kind": "snowflake", "account": "a", "user": "u", "role": "R", "warehouse": "WH"}
    assert job_access_key(sf) != job_access_key({**sf, "private_key_path": "other.p8"})


def test_setup_page_carries_the_callouts_and_the_gate():
    text = TestClient(app).get("/setup").text
    assert 'id="job-access-hint-bq"' in text
    assert 'id="job-access-hint-sf"' in text
    assert "gate: jobAccessGate" in text
    assert "/api/job_access" in text


def test_job_access_verdicts_land_inside_a_live_region_that_is_always_there():
    """A status region shown in the same tick its text is set is often not announced.
    Mutation: put ``role="status"`` back on the hidden callout and this goes red."""
    text = TestClient(app).get("/setup").text
    for kind in ("bq", "sf"):
        assert f'<div id="job-access-live-{kind}" role="status"><div class="callout" id="job-access-hint-{kind}" hidden></div></div>' in text
    assert 'class="callout" id="job-access-hint-bq" role="status"' not in text


def test_job_access_rings_are_named_and_turn_on_only_when_the_probe_is_sent():
    """The ring is the check running, not the debounce before it; on the warehouse label
    only one ring turns at a time. The browser harness proves the behaviour; these pin the shape."""
    text = TestClient(app).get("/setup").text
    for ring in ("job-access-loading-bq", "job-access-loading-sf", "warehouse-loading"):
        assert f'<span id="{ring}" class="loading" role="img" hidden aria-label=' in text
    assert 'const running = jobAccess.state === "pending" && !!jobAccess.sent;' in text
    assert 'setJobAccess({key, state: "pending", sent: false});\n  jobAccessTimer' in text
    assert '(id === "job-access-loading-sf" && listing)' in text


# --- layout probe billing split ---------------------------------------------


def test_partition_avg_bills_billing_and_qualifies_the_data_project(google_stack):
    job = MagicMock()
    job.result.return_value = [{"fc_avg": 7}]
    google_stack.client.query.return_value = job
    out = partition_avg_bytes(
        project="data-proj",
        billing_project="jobs-proj",
        dataset="analytics",
        table="events",
        location="EU",
    )
    assert out == 7
    assert google_stack.bigquery.Client.call_args.kwargs["project"] == "jobs-proj"
    sql = google_stack.client.query.call_args.args[0]
    assert "`data-proj.analytics.INFORMATION_SCHEMA.PARTITIONS`" in sql


def test_partition_avg_defaults_to_one_project(google_stack):
    job = MagicMock()
    job.result.return_value = []
    google_stack.client.query.return_value = job
    partition_avg_bytes(project="p", dataset="d", table="t", location="EU")
    assert google_stack.bigquery.Client.call_args.kwargs["project"] == "p"


def _avg_form():
    return {
        "kind": "bigquery",
        "project": "jobs-proj",
        "data_project": "data-proj",
        "location": "EU",
        "dataset": "analytics",
        "table_name": "events",
    }


def test_layout_probe_passes_billing_and_data_projects(monkeypatch):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return 5

    monkeypatch.setattr("factcat_app.layout.partition_avg_bytes", fake)
    got = _partition_avg(_avg_form(), {"partition": "occurred_at", "name": "events"})
    assert got == 5
    assert seen["project"] == "data-proj" and seen["billing_project"] == "jobs-proj"


def test_layout_probe_does_not_hide_a_job_denial(monkeypatch):
    """Mutation: swallow every AdapterError again (the 0.6.0 behaviour) and
    this goes red: a 403 on jobs.create must not look like a missing hint."""

    def deny(**kw):
        raise AdapterError(DENIED)

    monkeypatch.setattr("factcat_app.layout.partition_avg_bytes", deny)
    with pytest.raises(AdapterError, match="jobs.create"):
        _partition_avg(_avg_form(), {"partition": "occurred_at", "name": "events"})


def test_layout_probe_still_swallows_a_table_without_stats(monkeypatch):
    def missing(**kw):
        raise AdapterError("Not found: Table data-proj:analytics.events")

    monkeypatch.setattr("factcat_app.layout.partition_avg_bytes", missing)
    assert _partition_avg(_avg_form(), {"partition": "occurred_at", "name": "events"}) is None


def test_layout_probe_still_swallows_a_table_read_denial(monkeypatch):
    """A 403 on the stats table leaves the hint out; it is not a job denial."""

    def table_403(**kw):
        raise AdapterError(TABLE_READ_403)

    monkeypatch.setattr("factcat_app.layout.partition_avg_bytes", table_403)
    assert _partition_avg(_avg_form(), {"partition": "occurred_at", "name": "events"}) is None
