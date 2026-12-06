"""Setup's identifier pickers: the server's order, and a saved name carried over.

Mutations that must fail here: sort an identifier list on the page again; stop
passing the step's ``identifiers`` flag to ``fillSelect``; drop the flag from
the role or warehouse step; drop any branch of ``carriedPick``; paint a cached
list that holds a bare lower-case name.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from factcat_app.catalog import catalog_steps, fresh_catalog_lists
from factcat_app.main import APP_DIR, app

TEMPLATE = Path(APP_DIR) / "templates" / "setup.html"


def _node_path() -> str:
    """Node runs the page's own functions. Missing locally is a skip; in CI it is a failure."""
    node = shutil.which("node")
    if node is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI: these tests run the page's own functions")
        pytest.skip("node runs the page's own functions")
    return node


def _js_function(source: str, name: str) -> str:
    match = re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M)
    assert match, f"{name} not found in the page"
    return match.group(0)


def _call(name: str, *args):
    node = _node_path()
    source = TEMPLATE.read_text(encoding="utf-8")
    script = (
        _js_function(source, name)
        + f"console.log(JSON.stringify({name}(...{json.dumps(list(args))})));"
    )
    out = subprocess.run(
        [node, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return json.loads(out.stdout)


SENT = ["COMPUTE_WH", '"Mixed Case"', "MY_WH", '"my_wh"', "ZED"]


def test_an_identifier_list_is_painted_in_the_order_it_was_sent():
    assert _call("orderOptions", SENT, True) == SENT
    assert _call("orderOptions", list(reversed(SENT)), True) == list(reversed(SENT))


def test_other_selects_still_sort_by_raw_value():
    assert _call("orderOptions", ["b", '"z"', "A2"], False) == ['"z"', "A2", "b"]
    rows = [{"value": "b", "label": "B"}, {"value": "A", "label": "a"}]
    assert [r["value"] for r in _call("orderOptions", rows, False)] == ["A", "b"]


@pytest.mark.parametrize(
    ("values", "saved", "pick"),
    [
        (["COMPUTE_WH", '"my_wh"'], "my_wh", '"my_wh"'),
        (["COMPUTE_WH", "MY_WH", '"my_wh"'], "my_wh", "MY_WH"),
        (["COMPUTE_WH", '"My_Wh"'], "my_wh", "my_wh"),
        (["COMPUTE_WH"], "gone_wh", "gone_wh"),
        (["COMPUTE_WH", '"my_wh"'], "COMPUTE_WH", "COMPUTE_WH"),
        (["COMPUTE_WH", '"my_wh"'], '"my_wh"', '"my_wh"'),
        (['"MY_WH"', '"my_wh"'], '"my_wh"', '"my_wh"'),
        (['"A_WH"'], '"a_wh"', '"a_wh"'),
        (['"odd""wh"'], 'odd"wh', '"odd""wh"'),
        (["COMPUTE_WH"], "", ""),
    ],
    ids=[
        "quoted-twin", "upper-twin-wins", "other-case-is-not-it", "matches-nothing",
        "exact-bare", "exact-quoted", "quoted-never-upper-cased", "quoted-miss-kept",
        "inner-quote-escaped", "blank",
    ],
)
def test_a_saved_name_is_carried_to_the_option_it_ran_as(values, saved, pick):
    assert _call("carriedPick", values, saved) == pick


def test_identifier_steps_hand_their_flag_to_the_select():
    flagged = {s["id"] for s in catalog_steps("snowflake") if s.get("identifiers")}
    assert flagged == {"role", "warehouse"}
    source = TEMPLATE.read_text(encoding="utf-8")
    assert "fillSelect(el, rows, saved[step.id] || el.value, !!step.identifiers);" in source
    assert "fillSelect(el, items, pick, !!step.identifiers);" in source
    assert "for (const item of orderOptions(items, identifiers)) {" in source


def test_node_missing_fails_in_ci_and_skips_elsewhere(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setenv("CI", "true")
    # Caught broadly: a skip raised here would otherwise report this test as skipped.
    with pytest.raises(BaseException) as in_ci:
        _node_path()
    assert isinstance(in_ci.value, pytest.fail.Exception)
    monkeypatch.delenv("CI")
    with pytest.raises(BaseException) as local:
        _node_path()
    assert isinstance(local.value, pytest.skip.Exception)


def _list(*items):
    return {"scope": "xy\0U", "items": list(items)}


def test_a_cached_list_with_a_bare_lower_case_name_is_fetched_again():
    lists = {
        "warehouse": _list("COMPUTE_WH", "my_wh"),
        "role": _list("ANALYST", '"analyst"'),
        "database": _list("my_db"),
    }
    fresh = fresh_catalog_lists(lists)
    assert set(fresh) == {"role", "database"}  # other lists are stored names, used quoted
    assert fresh_catalog_lists({"role": _list("ANALYST", "Data Team")}) == {}
    assert fresh_catalog_lists({"warehouse": _list("A$B", '"aBC"')}) == {
        "warehouse": _list("A$B", '"aBC"')
    }


def test_setup_does_not_paint_a_stale_identifier_cache(tmp_path):
    cfg = Path(os.environ["FACTCAT_CONFIG"])
    cfg.write_text(
        json.dumps(
            {
                "kind": "snowflake",
                "account": "xy",
                "user": "U",
                "warehouse": "my_wh",
                "catalog_lists": {
                    "warehouse": _list("COMPUTE_WH", "my_wh"),
                    "role": _list("ANALYST", "PUBLIC"),
                },
            }
        ),
        encoding="utf-8",
    )
    text = TestClient(app).get("/setup").text
    seeded = json.loads(re.search(r"catalog_lists: (\{.*\}),\n", text).group(1))
    assert set(seeded) == {"role"}
    assert json.loads(cfg.read_text(encoding="utf-8"))["warehouse"] == "my_wh"
