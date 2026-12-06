"""Setup's identifier pickers list names in the order the server sent them.

Mutations that must fail here: rank a quoted option by its raw value again;
stop passing the step's ``identifiers`` flag to ``fillSelect``; drop the flag
from the role or warehouse step.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from factcat.warehouses.snowflake import list_roles, list_warehouses
from factcat_app.catalog import catalog_steps
from factcat_app.main import APP_DIR

TEMPLATE = Path(APP_DIR) / "templates" / "setup.html"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node runs the page's own functions")

STORED = ["COMPUTE_WH", "my_wh", "MY_WH", "Mixed Case", 'odd"name', "9LIVES", "ZED", "alpha"]


def _js_function(source: str, name: str) -> str:
    match = re.search(rf"^function {name}\(.*?^}}$", source, re.S | re.M)
    assert match, f"{name} not found in the page"
    return match.group(0)


def _rank(items: list[str], identifiers: bool) -> list[str]:
    source = TEMPLATE.read_text(encoding="utf-8")
    script = (
        _js_function(source, "optionSortKey")
        + _js_function(source, "rankOptions")
        + f"console.log(JSON.stringify(rankOptions({json.dumps(items)}, {json.dumps(identifiers)})));"
    )
    out = subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return json.loads(out.stdout)


def _served(monkeypatch, tmp_path, lister, column):
    """What the adapter offers for ``STORED``, through a stubbed driver."""
    key = tmp_path / "rsa_key.p8"
    key.write_text("-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n", encoding="utf-8")
    cur = MagicMock()
    cur.description = [(column,)]
    cur.fetchall.return_value = [(name,) for name in STORED]
    connector = MagicMock()
    connector.connect.return_value.cursor.return_value = cur
    monkeypatch.setattr("factcat.warehouses.snowflake._load_snowflake", lambda: connector)
    got = lister(account="xy12345", user="U", private_key_path=str(key))
    return got["warehouses"] if isinstance(got, dict) else got


@needs_node
@pytest.mark.parametrize(
    ("lister", "column"), [(list_warehouses, "name"), (list_roles, "role")], ids=["warehouses", "roles"]
)
def test_the_page_keeps_the_servers_order_for_quoted_names(monkeypatch, tmp_path, lister, column):
    served = _served(monkeypatch, tmp_path, lister, column)
    assert '"my_wh"' in served and "COMPUTE_WH" in served
    assert _rank(list(reversed(served)), True) == served
    assert served.index("MY_WH") + 1 == served.index('"my_wh"')  # a tie on case, in name order
    assert _rank(served, True)[0] == '"9LIVES"' and _rank(served, True)[-1] == "ZED"


@needs_node
def test_other_selects_still_sort_by_raw_value():
    assert _rank(["b", '"z"', "A2"], False) == ['"z"', "A2", "b"]


def test_identifier_steps_hand_their_flag_to_the_select():
    flagged = {s["id"] for s in catalog_steps("snowflake") if s.get("identifiers")}
    assert flagged == {"role", "warehouse"}
    source = TEMPLATE.read_text(encoding="utf-8")
    assert "fillSelect(el, rows, saved[step.id] || el.value, !!step.identifiers);" in source
    assert "fillSelect(el, items, pick, !!step.identifiers);" in source
    assert "for (const item of rankOptions(items, identifiers)) {" in source
