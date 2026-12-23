"""The retention example in the docs, run as written, on a 30-day bill.

Each block is lifted from the page a reader copies it from. Expected values are
worked out by hand from ``BILLS``.

Mutations: put ``period_days=35`` back in any one of the three, or widen its
grace to 6 days -> red.
"""

from __future__ import annotations

import dataclasses
import re
import textwrap
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest

import factcat
from factcat import RetentionSpec, retention_sql

ENGINE = Path(__file__).resolve().parents[1]
START = date(2026, 1, 1)

# Days after the start on which each subscription paid or failed to pay.
BILLS = {
    "on_time": [(d, "collected") for d in (0, 30, 60, 90, 120, 150, 180, 210)],
    "four_days_late": [(d, "collected") for d in (0, 34, 64, 94, 124, 154, 184)],
    # One day past the grace on every bill after the first.
    "six_days_late": [(d, "collected") for d in (0, 36, 66, 96, 126, 156, 186)],
    # The third bill fails and is never collected.
    "churned": [(0, "collected"), (30, "collected"), (60, "failed")],
}


def _readme_block(path: Path) -> str:
    blocks = re.findall(r"```python\n(.*?)```", path.read_text(encoding="utf-8"), re.S)
    (block,) = [b for b in blocks if "RetentionSpec(" in b]
    return block


def _example(source: str) -> RetentionSpec:
    code = {
        "root README": lambda: _readme_block(ENGINE.parents[1] / "README.md"),
        "PyPI README": lambda: _readme_block(ENGINE / "README.md"),
        "module docstring": lambda: textwrap.dedent(factcat.__doc__.split("\n", 1)[1]),
    }[source]()
    scope: dict = {}
    exec(code, scope)  # our own docs, including the print(...) a reader would run
    return scope["spec"]


def _pct(spec: RetentionSpec, names: list[str]) -> dict[int, float]:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE payments (subscription_id VARCHAR, sub_start DATE, paid_at DATE, status VARCHAR)"
    )
    rows = [(n, START, START + timedelta(days=d), s) for n in names for d, s in BILLS[n]]
    con.executemany("INSERT INTO payments VALUES (?, ?, ?, ?)", rows)
    spec = dataclasses.replace(spec, table="payments", n_periods=6)
    return {period: float(pct) for _, period, _, _, pct, *_ in con.execute(retention_sql(spec)).fetchall()}


@pytest.mark.parametrize("source", ["root README", "PyPI README", "module docstring"])
def test_the_documented_example_reads_a_30_day_biller_correctly(source):
    # Period 0: all four paid on day 0 -> 4/4.
    # Period 1: six_days_late is outside the grace -> 3/4.
    # Periods 2 to 6: the churned one is out too -> 2/4.
    assert _pct(_example(source), list(BILLS)) == {
        0: 100.0, 1: 75.0, 2: 50.0, 3: 50.0, 4: 50.0, 5: 50.0, 6: 50.0,
    }


def test_the_grace_added_to_the_period_loses_a_subscription_that_always_pays():
    """What both READMEs say goes wrong with 35-day periods.

    Day 30 is still period 0. Days 60, 90, 120 and 150 are days 25, 20, 15 and
    10 of periods 1 to 4: outside the 5 days. Day 180 is day 5 of period 5, and
    day 210 is day 0 of period 6.
    """
    wrong = dataclasses.replace(_example("root README"), period_days=35)
    assert _pct(wrong, ["on_time"]) == {0: 100.0, 1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 100.0, 6: 100.0}
