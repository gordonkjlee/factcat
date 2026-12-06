"""The live tier's retry, checked without a warehouse.

The tier is hand-run, so this is the only place CI sees its harness.
"""

from __future__ import annotations

import pytest

from factcat.warehouses import AdapterError
from factcat.warehouses.bigquery import BigQueryAdapter
from tests.live import conftest as live


class _Refusal(Exception):
    def __init__(self, code: int, errors: tuple = ()) -> None:
        super().__init__(f"{code}")
        self.code = code
        self.errors = errors


def _adapter_error(cause: Exception) -> AdapterError:
    err = AdapterError("refused")
    err.__cause__ = cause
    return err


FRONT_END = _Refusal(403)
ACCESS_DENIED = _Refusal(403, ({"reason": "accessDenied"},))


@pytest.fixture()
def calls(monkeypatch):
    """Replace the product's run with a script of outcomes; no sleeping."""
    script: list = []
    seen: list = []
    waits: list = []

    def run(self, sql, *, dry_run=False):
        seen.append((sql, dry_run))
        outcome = script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(BigQueryAdapter, "run", run)
    monkeypatch.setattr(live.time, "sleep", waits.append)
    return script, seen, waits


def _patient() -> live.PatientBigQuery:
    return live.PatientBigQuery(project="p", location="EU")


def test_a_front_end_refusal_is_asked_again(calls):
    script, seen, waits = calls
    script += [_adapter_error(FRONT_END), "ok"]
    assert _patient().run("SELECT 1", dry_run=True) == "ok"
    assert seen == [("SELECT 1", True), ("SELECT 1", True)]
    assert waits == [live.FRONT_END_WAITS[0]]


def test_a_permission_bigquery_denies_is_not_retried(calls):
    script, seen, waits = calls
    script += [_adapter_error(ACCESS_DENIED), "never"]
    with pytest.raises(AdapterError):
        _patient().run("SELECT 1", dry_run=True)
    assert len(seen) == 1 and waits == []


def test_any_other_failure_is_not_retried(calls):
    script, seen, waits = calls
    script += [_adapter_error(_Refusal(400)), "never"]
    with pytest.raises(AdapterError):
        _patient().run("SELECT 1")
    assert len(seen) == 1 and waits == []


def test_a_refusal_that_persists_still_fails(calls):
    script, seen, waits = calls
    script += [_adapter_error(FRONT_END)] * (len(live.FRONT_END_WAITS) + 1)
    with pytest.raises(AdapterError):
        _patient().run("SELECT 1", dry_run=True)
    assert len(seen) == len(live.FRONT_END_WAITS) + 1
    assert waits == list(live.FRONT_END_WAITS)
