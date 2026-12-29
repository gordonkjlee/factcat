"""The root README and the PyPI page make the same claims.

The PyPI long description is the README beside pyproject.toml; the root README
is the long document. They ship on different pages and have drifted before.

Mutation: delete the Snowflake "experimental" caveat from the engine README
-> red.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1]
READMES = {"root": ENGINE.parents[1] / "README.md", "pypi": ENGINE / "README.md"}


@pytest.fixture(params=sorted(READMES), ids=sorted(READMES))
def readme(request: pytest.FixtureRequest) -> str:
    return READMES[request.param].read_text(encoding="utf-8")


def test_snowflake_is_experimental_wherever_it_is_named(readme: str):
    assert "Snowflake" in readme
    assert "experimental" in readme


def test_managed_tables_are_disclosed(readme: str):
    assert "fc_column_index" in readme or "managed tables" in readme.lower()


def test_event_volume_is_described_on_both(readme: str):
    flat = " ".join(readme.split())
    assert "Event volume" in flat and "rows per charted event per period" in flat


def test_compare_is_described_on_both(readme: str):
    flat = " ".join(readme.split())
    assert "Compare lays the same chart over an earlier period" in flat.replace("**", "")
    assert "a year earlier" in flat
    assert "(now − before) ÷ before, measured against the size of the earlier value" in flat
    assert '"no base" when the earlier value is 0 or missing' in flat
    assert "An hour is compared with the same hour on the clock" in flat
    assert '"clocks changed"' in flat


def test_saved_reports_are_described_on_both(readme: str):
    flat = " ".join(readme.split()).replace("**", "")
    assert "Save keeps the chart under a name" in flat
    assert "never its results" in flat
    assert "Opening a report runs nothing" in flat
    assert "`.factcat.reports.json`" in flat
    assert "events, funnel and retention" in flat.lower()
    assert "saving is on events" not in flat.lower()


def test_pypi_page_names_the_launch_path():
    text = READMES["pypi"].read_text(encoding="utf-8")
    assert "\nfactcat\n" in text  # the console script, as the command to run
    assert "http://127.0.0.1:8000" in text


def test_both_pages_show_the_same_screenshots_and_the_files_exist():
    """The PyPI page cannot resolve repo paths, so it names the same files by URL.

    Mutation: drop the Retention screenshot from the PyPI README -> red.
    """
    import re

    names = {}
    for key, path in READMES.items():
        srcs = re.findall(r'<img[^>]*\bsrc="([^"]*brand/screenshots/[^"]+)"', path.read_text(encoding="utf-8"))
        names[key] = sorted(s.rsplit("/", 1)[1] for s in srcs)
    assert names["root"] and names["root"] == names["pypi"]
    for name in names["root"]:
        assert (ENGINE.parents[1] / "brand" / "screenshots" / name).is_file(), name


def test_both_pages_open_with_the_same_cat():
    """The mark under the title, by repo path on GitHub and by URL on PyPI.

    Mutation: drop the cat from the PyPI README -> red.
    """
    import re

    cats = {}
    for key, path in READMES.items():
        head = path.read_text(encoding="utf-8").split("\n## ", 1)[0]
        cats[key] = re.findall(r'<img[^>]*\bsrc="[^"]*factcat_app/static/([^"/]+\.jpg)"', head)
    assert cats["root"] == ["waiting.jpg"] and cats["pypi"] == cats["root"]
    assert (ENGINE / "factcat_app" / "static" / "waiting.jpg").is_file()
