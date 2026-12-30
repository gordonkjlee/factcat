"""CI deals the browser tests out over several runners: each must run once, on one of them."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.ui.conftest import deal

CI = Path(__file__).resolve().parents[3] / ".github" / "workflows" / "ci.yml"


@pytest.mark.parametrize("groups", range(1, 9))
def test_every_test_has_one_group_and_the_groups_are_even(groups):
    files = ["test_a.py"] * 40 + ["test_gallery.py"] * 5 + ["test_z.py"] * 57
    to = deal(files, groups)
    assert len(to) == len(files) and set(to) == set(range(1, groups + 1))
    sizes = [to.count(g) for g in range(1, groups + 1)]
    assert max(sizes) - min(sizes) <= 1
    assert {g for f, g in zip(files, to) if f == "test_gallery.py"} == {1}


def test_ci_runs_every_group():
    """Mutation: take a number out of the matrix and that group's tests never run."""
    text = CI.read_text(encoding="utf-8")
    listed = [int(n) for n in re.search(r"group: \[([\d, ]+)\]", text)[1].split(",")]
    of = int(re.search(r"FC_UI_GROUP: \$\{\{ matrix\.group \}\}/(\d+)", text)[1])
    assert listed == list(range(1, of + 1))


def test_the_check_people_read_fails_when_a_group_does():
    job = CI.read_text(encoding="utf-8").split("\n  ui-screenshots:\n")[1]
    assert "needs: ui-group\n" in job
    assert 'test "${{ needs.ui-group.result }}" = success' in job
