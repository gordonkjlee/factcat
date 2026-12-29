"""Screen sentences that have one definition: the server's, handed to the page.

Each guard names the mutation that must turn it red.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from factcat.warehouses import AdapterError
from factcat_app.filters import EXPLAIN
from factcat_app.main import NO_LOGIN, _client_error, app, source_line
from factcat_app.query import FUNNEL_COPY
from tests._node import require_node

TEMPLATES = Path(__file__).resolve().parents[1] / "factcat_app" / "templates"
MAPPED = {
    "project": "p",
    "location": "EU",
    "table": "analytics.events",
    "entity": "workspace_id",
    "entity_label": "Workspace",
    "entity_label_plural": "Workspaces",
    "event_time": "occurred_at",
    "event_column": "event_name",
    "event_names": ["signup", "paid"],
}


def _mapped(tmp_path, **extra):
    (tmp_path / "factcat.json").write_text(json.dumps({**MAPPED, **extra}), encoding="utf-8")


def test_a_missing_google_login_points_at_the_setup_control(monkeypatch):
    """The adapter's sentence quotes a shell command in backticks for a library
    caller; on screen it is the app's own sentence. Mutation: show str(exc) for
    an error marked no_login -> red."""
    raw = AdapterError("BigQuery credentials not found. Run `gcloud auth application-default login`.",
                       no_login=True)

    def refuse(form):
        raise raw

    monkeypatch.setattr("factcat_app.main.write_access_from_form", refuse)
    res = TestClient(app).post("/api/write_access", json={"kind": "bigquery"})
    assert res.status_code == 400
    assert res.json()["error"] == NO_LOGIN
    # Setup renders the marked command as code; a report screen's reason is plain text.
    assert "`gcloud auth application-default login`" in NO_LOGIN
    assert _client_error(raw) == NO_LOGIN.replace("`", "")
    assert "Sign in with a key file instead" in NO_LOGIN
    # The control it names is the one Setup shows.
    assert "<summary>Sign in with a key file instead</summary>" in (TEMPLATES / "setup.html").read_text(
        encoding="utf-8")


def test_an_ordinary_adapter_error_keeps_its_own_words():
    assert _client_error(AdapterError("Access Denied: Table p:d.t")) == "Access Denied: Table p:d.t"


def test_the_source_line_is_one_sentence_on_every_report(tmp_path):
    """Mutation: put the dotted fragments back on any one screen -> red."""
    _mapped(tmp_path)
    want = "Reading analytics.events. Each workspace is a workspace_id; each event's time is occurred_at."
    assert source_line(MAPPED) == want
    client = TestClient(app)
    for path in ("/events", "/funnel"):
        assert f'<p class="summary">{want}</p>'.replace("'s ", "&#39;s ") in client.get(path).text, path
    retention = client.get("/retention").text
    assert ("Reading analytics.events, Setup&#39;s table. Each workspace is a workspace_id; "
            "each event&#39;s time is occurred_at.") in retention
    for name in ("index.html", "funnel.html", "retention.html"):
        assert "· {{ config" not in (TEMPLATES / name).read_text(encoding="utf-8"), name


def test_the_source_line_takes_the_columns_article():
    """Mutation: hard-code "a" before the id column again -> red."""
    line = source_line({**MAPPED, "entity_label": "Account", "entity": "account_id"})
    assert "Each account is an account_id;" in line
    assert "Each account is a user_id;" in source_line({**MAPPED, "entity_label": "Account", "entity": "user_id"})


def test_a_blank_label_names_the_id_column_not_a_guess():
    line = source_line({**MAPPED, "entity_label": ""})
    assert line == "Reading analytics.events. Each event's id is workspace_id; each event's time is occurred_at."


def test_the_funnel_refusals_are_the_servers_on_the_page_too(tmp_path):
    """The page refuses before it asks; the words are the server's. Mutation:
    write any of these sentences into funnel.html as a literal -> red."""
    page = (TEMPLATES / "funnel.html").read_text(encoding="utf-8")
    for text in FUNNEL_COPY.values():
        for fragment in re.split(r"\{\w+\}", text):
            assert len(fragment) < 8 or fragment not in page, text
    assert "const FUNNEL_COPY = {{ funnel_copy|tojson }};" in page
    _mapped(tmp_path)
    html = TestClient(app).get("/funnel").text
    assert json.dumps(FUNNEL_COPY["step_empty"]) in html


def test_the_measure_tooltips_come_from_explain_in_their_words(tmp_path):
    """Mutation: hand-write a measure title in index.html again -> red."""
    _mapped(tmp_path)
    html = TestClient(app).get("/events").text
    assert 'title="How many times it happened in each period."' in html
    assert 'title="How many different workspaces did it."' in html
    assert 'title="Times it happened, divided by the workspaces that did it."' in html
    assert 'title="Average number of different values per workspace."' in html
    page = (TEMPLATES / "index.html").read_text(encoding="utf-8")
    for key in ("title_total", "title_uniques", "title_average", "title_distinct"):
        assert EXPLAIN["plain"][key] not in page and f'explainText("{key}"' in page


def _chip_functions() -> str:
    src = (TEMPLATES / "components" / "estimate-chip" / "estimate-chip.js").read_text(encoding="utf-8")
    src = re.sub(r"\{#-.*?-#\}", "", src, flags=re.S)
    start = src.index("function formatBytes(")
    end = src.index("// ``note`` names a share")
    return src[start:end]


@pytest.mark.parametrize(("args", "want"), [
    ("12 * GB, 10 * GB, false",
     "Not run: it would read 12\u00a0GB, over your 10\u00a0GB limit. "
     "Tick \u201cRun over the limit\u201d to run it once, or pick fewer dates."),
    ("12 * GB, null, true",
     "Not run: it would read 12\u00a0GB. This limit is your BigQuery project's own, not Factcat's."),
    ("null, 10 * GB, false",
     "Not run: it would read more than the limit. "
     "Tick \u201cRun over the limit\u201d to run it once, or pick fewer dates."),
], ids=["ours", "theirs", "no-figure"])
def test_one_over_the_limit_sentence_for_every_report(args, want):
    """Runs the chip's own function. Mutation: drop the way past it, or name
    the tickbox by a hard-coded string that is not its label -> red."""
    node = require_node()
    label = re.search(r'<label for="override_cap"[^>]*>([^<]+)</label>',
                      (TEMPLATES / "components" / "run-toolbar" / "run-toolbar.html").read_text(encoding="utf-8"))
    script = (
        "const GB = 1024 ** 3;\n"
        f"const document = {{querySelector: () => ({{textContent: {json.dumps(label.group(1))}}})}};\n"
        + _chip_functions()
        + f"\nconsole.log(JSON.stringify(overCapCopy({args})));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == want
    for name in ("index.html", "funnel.html", "retention.html"):
        page = (TEMPLATES / name).read_text(encoding="utf-8")
        assert "overCapCopy(" in page and "over the byte limit" not in page, name


def test_the_theme_button_names_what_a_press_does(tmp_path, monkeypatch):
    """Mutation: name the current theme again -> red."""
    prefs = tmp_path / "prefs.json"
    monkeypatch.setenv("FACTCAT_PREFS", str(prefs))
    for theme, to in (("light", "Switch to dark theme"), ("dark", "Switch to light theme")):
        prefs.write_text(json.dumps({"theme": theme}), encoding="utf-8")
        html = TestClient(app).get("/preferences").text
        assert f'title="{to}" aria-label="{to}"' in html, theme
        assert 'data-to-light="Switch to light theme" data-to-dark="Switch to dark theme"' in html
    # A press swaps the name from those two attributes; the script holds no wording of its own.
    assert "const to = themeEl.value === \"dark\" ? themeBtn.dataset.toLight : themeBtn.dataset.toDark;" in html


@pytest.mark.parametrize(("kind", "shown"), [("bigquery", True), ("snowflake", False)])
def test_the_lookback_names_the_scan_limit_only_where_it_exists(tmp_path, kind, shown):
    """Snowflake has no scan limit, so "above" would point at Most rows in a
    result. Mutation: drop the kind gate on the server or in syncKindUi -> red."""
    _mapped(tmp_path, kind=kind)
    html = TestClient(app).get("/setup").text
    note = re.search(r'<span class="hint" id="lookback-cap-note"( hidden)?>([^<]*)</span>', html)
    assert note and note.group(2) == "This read is not stopped by Most a query may read."
    assert (note.group(1) is None) is shown, kind
    assert "Most a query may read (GB)" in html
    # The page hides it with the limit it names, on every kind change.
    assert ('document.getElementById("scan-cap-wrap").hidden = snow;\n'
            '  document.getElementById("lookback-cap-note").hidden = snow;') in html


def test_the_plain_ticks_and_empty_states_are_on_the_pages(tmp_path):
    """Mutation: put back "Pruning is effective", "No rows yet" or the entity
    guess in the Funnel empty result -> red."""
    _mapped(tmp_path)
    client = TestClient(app)
    setup = client.get("/setup").text
    assert '"Date filters read only the dates they need" + (grain ? " (" + grain + ")." : ".")' in setup
    funnel = client.get("/funnel").text
    assert 'else copy.textContent = "Press Run to see the funnel.";' in funnel
    assert "const ENTITY_LABELLED = true;" in funnel
    assert 'FUNNEL_COPY.empty_named.replace("{entities}", ENTITIES_WORD);' in funnel
    assert FUNNEL_COPY["empty_named"] == "No {entities} did step 1 in these dates."
    retention = client.get("/retention").text
    assert 'cardsIncomplete() || "Press Run to see the chart.";' in retention
    for page in (funnel, retention):
        assert "No rows yet" not in page
    _mapped(tmp_path, entity_label="")
    assert "const ENTITY_LABELLED = false;" in TestClient(app).get("/funnel").text


@pytest.mark.parametrize("label", ["", "  "])
def test_a_blank_entity_label_names_the_id_column_on_every_screen(tmp_path, label):
    """Mutation: put back `entity_label_plural or "Users"` on Events, or
    "Entities" in entity_words' heading -> red."""
    _mapped(tmp_path, entity_label=label, entity_label_plural="")
    client = TestClient(app)
    events = client.get("/events").text
    assert re.search(r'<option value="uniques"[^>]*>Unique workspace_id</option>', events)
    assert re.search(r'<option value="average"[^>]*>Average per workspace_id</option>', events)
    assert ">Weekly active workspace_id</option>" in events
    for page in ("/funnel", "/retention"):
        html = client.get(page).text
        assert ">workspace_id</th>" in html, page
        assert "Entities" not in html, page
    for html in (events, client.get("/funnel").text, client.get("/retention").text):
        assert "Unique Users" not in html and ">Users<" not in html
        assert 'id="entity_label_plural" value="Users"' not in html


@pytest.mark.parametrize("held", [{}, {"entity_label": None, "entity_label_plural": None}], ids=["no key", "null"])
def test_a_label_the_file_does_not_hold_is_blank(tmp_path, held):
    """Mutation: put "User" back in config.DEFAULTS -> red."""
    from factcat_app.config import entity_words, load, save

    path = tmp_path / "factcat.json"
    path.write_text(json.dumps({"entity": "account_id", **held}), encoding="utf-8")
    assert entity_words(load())["heading"] == "account_id"
    save({"panes": {}})
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert (stored["entity_label"], stored["entity_label_plural"]) == ("", "")


def test_a_label_with_no_plural_gets_its_own(tmp_path):
    """Mutation: put "Users" back in config.DEFAULTS["entity_label_plural"] -> red."""
    from factcat_app.config import entity_words, load

    (tmp_path / "factcat.json").write_text(
        json.dumps({"entity": "id", "entity_label": "Kid", "entity_label_plural": None}), encoding="utf-8")
    assert entity_words(load())["heading"] == "Kids"


def test_a_blank_label_never_reads_as_a_guessed_word():
    """Mutation: let entity_words fall back to a fixed word -> red."""
    from factcat_app.config import entity_words

    assert entity_words({"entity": "account_id", "entity_label": ""}) == {
        "one": "account_id", "many": "account_id", "heading": "account_id", "labelled": False,
        "an_one": "an account_id",
    }
    assert entity_words({"entity": "user_id"})["an_one"] == "a user_id"
    assert entity_words({"entity": "ACCOUNT_ID", "entity_label_plural": "Users"})["many"] == "ACCOUNT_ID"
    assert entity_words({"entity": "x", "entity_label": "Kid"})["many"] == "Kids"
    # Nothing mapped yet: the plain noun, never an empty word in a sentence.
    assert entity_words({})["one"] == "entity" and entity_words({})["many"] == "entities"
    # An id column keeps its own spelling in Active copy too, as the page writes it.
    from factcat_app.query import active_grain_reason

    assert active_grain_reason({"entity": "ACCOUNT_ID"}).startswith("Active ACCOUNT_ID are")
