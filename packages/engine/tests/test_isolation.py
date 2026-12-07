"""The suite can never touch the real mapping or the real saved reports.

`config_path()` falls back to a CWD-relative `.factcat.json`, and the
directory pytest runs from has held a production mapping with managed tables
on automatic. The autouse fixture in conftest.py is the only structural guard.

Mutation: remove the FACTCAT_CONFIG line from `isolate_user_state` and the
first test goes red (the path resolves under the working directory, not
tmp_path). Remove the FACTCAT_REPORTS line and
``test_no_test_can_resolve_the_real_reports_file`` goes red the same way.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from factcat_app.config import config_path
from factcat_app.main import app
from factcat_app.reports import REPORTS_FILE, reports_path


def test_no_test_can_resolve_the_real_mapping(tmp_path):
    resolved = config_path()
    assert resolved.parent == tmp_path.resolve()
    assert resolved.name == "factcat.json"
    assert not resolved.exists()


def test_no_test_can_resolve_the_real_reports_file(tmp_path):
    resolved = reports_path()
    assert resolved.parent == tmp_path.resolve()
    assert resolved.name == "reports.json"
    assert not resolved.exists()


def test_reports_file_defaults_to_beside_the_mapping(monkeypatch):
    monkeypatch.delenv("FACTCAT_REPORTS")
    assert reports_path() == config_path().with_name(REPORTS_FILE)


def test_build_info_names_the_mapping_by_basename_only():
    info = TestClient(app).get("/api/build").json()
    assert info["config"] == Path(os.environ["FACTCAT_CONFIG"]).name
    assert "/" not in info["config"] and "\\" not in info["config"]
