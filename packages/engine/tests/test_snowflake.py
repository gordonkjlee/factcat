"""Snowflake adapter: mock the official client, no network."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from factcat.warehouses import AdapterError, DryRunNotSupported, connect
from factcat.warehouses.snowflake import (
    SnowflakeAdapter,
    _load_snowflake,
    WarehouseNotUsable,
    can_run_statement,
    list_roles,
    list_warehouses,
    schema_write_privileges,
)


def _adapter(**extra):
    kwargs = dict(
        account="xy12345",
        user="ANALYST",
        warehouse="COMPUTE_WH",
        database="ANALYTICS",
        schema="MARTS",
        private_key_path="rsa_key.p8",
    )
    kwargs.update(extra)
    return SnowflakeAdapter(**kwargs)


@pytest.fixture()
def snowflake_stack(monkeypatch, tmp_path):
    key = tmp_path / "rsa_key.p8"
    key.write_text("-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n", encoding="utf-8")
    connector = MagicMock()
    ctx = MagicMock()
    cur = MagicMock()
    cur.description = [("N",)]
    cur.fetchall.return_value = [(1,)]
    cur.sfqid = "sf-job-1"
    ctx.cursor.return_value = cur
    connector.connect.return_value = ctx
    monkeypatch.setattr(
        "factcat.warehouses.snowflake._load_snowflake", lambda: connector
    )
    return SimpleNamespace(connector=connector, ctx=ctx, cur=cur, key=str(key))


def test_dry_run_raises_without_executing(snowflake_stack):
    adapter = _adapter(private_key_path=snowflake_stack.key)
    with pytest.raises(DryRunNotSupported):
        adapter.run("SELECT 1", dry_run=True)
    snowflake_stack.connector.connect.assert_not_called()


def test_run_returns_dicts(snowflake_stack):
    """Keys come back as written, not as Snowflake reports them.

    The driver hands over `N` for `SELECT 1 AS n`, because Snowflake resolves
    unquoted identifiers upper-cased. Confirmed against a real account on
    2026-09-06: `cur.description[0][0]` for `SELECT 1 AS fc_rows` was `'FC_ROWS'`. Every consumer reads by the name it
    generated - `row.get("bucket")`, `row.get("fc_bookmark")` - so an
    unfolded key is None, `int(None or 0)` is a silent zero, and charts render
    empty with no error anywhere. Every identifier this project generates is
    unquoted, so lowering cannot collide.

    Mutation: hand back `col[0]` unchanged.
    """
    adapter = _adapter(private_key_path=snowflake_stack.key)
    result = adapter.run("SELECT 1 AS n")
    snowflake_stack.cur.execute.assert_called_once_with("SELECT 1 AS n")
    assert result.rows == [{"n": 1}]
    assert result.bytes_processed is None
    assert result.bytes_billed is None
    assert result.job_id == "sf-job-1"
    snowflake_stack.cur.close.assert_called()
    snowflake_stack.ctx.close.assert_called()


def test_connect_kwargs_use_jwt_and_key_file(snowflake_stack):
    adapter = _adapter(private_key_path=snowflake_stack.key)
    adapter.run("SELECT 1")
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert kwargs["authenticator"] == "SNOWFLAKE_JWT"
    assert kwargs["private_key_file"] == snowflake_stack.key
    assert kwargs["account"] == "xy12345"
    assert "password" not in kwargs
    assert "project" not in kwargs


def test_connect_kwargs_set_statement_timeout(snowflake_stack):
    """The connection timeout is also the server-side statement ceiling.

    `login_timeout` and `network_timeout` only make the client stop
    waiting; the warehouse keeps running the statement and keeps billing.
    `STATEMENT_TIMEOUT_IN_SECONDS` is the only spend bound Snowflake gives
    us, so it must ride on every session with the same number.

    Mutation: drop the `session_parameters` key.
    """
    adapter = _adapter(private_key_path=snowflake_stack.key, timeout=90)
    adapter.run("SELECT 1")
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert kwargs["session_parameters"] == {"STATEMENT_TIMEOUT_IN_SECONDS": 90}
    assert kwargs["login_timeout"] == 90
    assert kwargs["network_timeout"] == 90


def test_missing_key_file_is_adapter_error(tmp_path):
    adapter = _adapter(private_key_path=str(tmp_path / "missing.p8"))
    with pytest.raises(AdapterError, match="not found") as exc:
        adapter.run("SELECT 1")
    # Only a missing Google login is worded by the app as "no login"; this keeps its own words.
    assert exc.value.no_login is False


def test_a_refused_connection_keeps_its_own_words(snowflake_stack):
    snowflake_stack.connector.connect.side_effect = RuntimeError("Incorrect username or password was specified.")
    with pytest.raises(AdapterError, match="Incorrect username") as exc:
        _adapter(private_key_path=snowflake_stack.key).run("SELECT 1")
    assert exc.value.no_login is False


def test_connect_factory_uses_snowflake_fields(snowflake_stack):
    adapter = connect(
        "snowflake",
        account="xy12345",
        user="ANALYST",
        warehouse="COMPUTE_WH",
        database="ANALYTICS",
        schema="MARTS",
        private_key_path=snowflake_stack.key,
    )
    adapter.run("SELECT 1")
    assert snowflake_stack.connector.connect.called


def test_required_fields():
    with pytest.raises(ValueError, match="account"):
        _adapter(account="")
    with pytest.raises(ValueError, match="warehouse"):
        _adapter(warehouse="")


def test_externalbrowser_does_not_need_a_key(snowflake_stack):
    adapter = _adapter(
        private_key_path="",
        authenticator="externalbrowser",
    )
    adapter.run("SELECT 1")
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert kwargs["authenticator"] == "externalbrowser"
    assert kwargs["client_store_temporary_credential"] is True
    assert "private_key_file" not in kwargs


def test_key_pair_still_requires_a_file():
    with pytest.raises(ValueError, match="private_key_path"):
        _adapter(private_key_path="", authenticator="key_pair")


def test_list_warehouses_does_not_need_compute_warehouse(snowflake_stack):
    snowflake_stack.cur.description = [("name",), ("is_default",)]
    snowflake_stack.cur.fetchall.return_value = [
        ("LOAD_WH", "N"),
        ("COMPUTE_WH", "Y"),
    ]
    payload = list_warehouses(
        account="xy12345",
        user="ANALYST",
        private_key_path=snowflake_stack.key,
        role="ANALYST",
    )
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert "warehouse" not in kwargs
    assert kwargs["role"] == "ANALYST"
    snowflake_stack.cur.execute.assert_called_with("SHOW WAREHOUSES")
    assert payload["warehouses"] == ["COMPUTE_WH", "LOAD_WH"]
    assert payload["default"] == "COMPUTE_WH"


def test_list_warehouses_quotes_a_name_that_would_not_survive_upper_casing(snowflake_stack):
    """A bare pick resolves upper-cased, so only an upper-case name may be offered bare.

    Mutation: offer every name bare again and this goes red.
    """
    snowflake_stack.cur.description = [("name",), ("is_default",)]
    snowflake_stack.cur.fetchall.return_value = [
        ("COMPUTE_WH", "N"),
        ("my_wh", "Y"),
        ("Mixed Case", "N"),
        ('odd"name', "N"),
        ("9LIVES", "N"),
        ("aBC", "N"),
        ("A$B", "N"),
    ]
    payload = list_warehouses(
        account="xy12345", user="ANALYST", private_key_path=snowflake_stack.key
    )
    assert payload["warehouses"] == [
        '"9LIVES"',
        "A$B",
        '"aBC"',
        "COMPUTE_WH",
        '"Mixed Case"',
        '"my_wh"',
        '"odd""name"',
    ]
    assert payload["default"] == '"my_wh"'


@pytest.mark.parametrize("stored", ["COMPUTE_WH", "my_wh", "Mixed Case", 'odd"name'])
def test_a_listed_warehouse_is_the_one_the_probe_finds(snowflake_stack, stored):
    """The offered spelling goes to the driver as listed and reads back as the stored name.

    Mutation: offer every name bare again and the lower-case ones are refused.
    """
    snowflake_stack.cur.description = [("name",), ("is_default",)]
    snowflake_stack.cur.fetchall.return_value = [(stored, "N")]
    offered = list_warehouses(
        account="xy12345", user="ANALYST", private_key_path=snowflake_stack.key
    )["warehouses"][0]
    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", stored)]
    got = can_run_statement(
        account="xy12345",
        user="ANALYST",
        warehouse=offered,
        private_key_path=snowflake_stack.key,
    )
    assert snowflake_stack.connector.connect.call_args.kwargs["warehouse"] == offered
    assert got["warehouse"] == stored


def test_list_roles_quotes_a_name_that_would_not_survive_upper_casing(snowflake_stack):
    """Mutation: offer every role bare again and this goes red."""
    snowflake_stack.cur.description = [("role",)]
    snowflake_stack.cur.fetchall.return_value = [
        ("ANALYST",), ("analyst",), ("Data Team",), ('odd"role',), ("PUBLIC",), ("aBC",), ("A$B",)
    ]
    names = list_roles(account="xy12345", user="U", private_key_path=snowflake_stack.key)
    assert names == [
        "A$B", '"aBC"', "ANALYST", '"analyst"', '"Data Team"', '"odd""role"', "PUBLIC"
    ]


@pytest.mark.parametrize("stored", ["ANALYST", "analyst", "Data Team", 'odd"role'])
def test_a_listed_role_is_the_one_the_probe_and_the_grant_check_use(snowflake_stack, stored):
    """The offered spelling goes to the driver as listed; the grants are read for the stored name.

    Mutation: match the grantee against the pick with its quotes on and the quoted roles go red.
    """
    snowflake_stack.cur.description = [("role",)]
    snowflake_stack.cur.fetchall.return_value = [(stored,)]
    offered = list_roles(account="xy12345", user="U", private_key_path=snowflake_stack.key)[0]
    auth = dict(account="xy12345", user="U", role=offered, private_key_path=snowflake_stack.key)

    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [(stored, "WH")]
    got = can_run_statement(warehouse="WH", **auth)
    assert snowflake_stack.connector.connect.call_args.kwargs["role"] == offered
    assert got["role"] == stored

    snowflake_stack.cur.description = [("privilege",), ("grantee_name",)]
    snowflake_stack.cur.fetchall.return_value = [("CREATE TABLE", stored)]
    grants = schema_write_privileges(database="DB", schema="S", **auth)
    assert grants["create_table"] is True
    snowflake_stack.cur.fetchall.return_value = [("CREATE TABLE", "SOMEONE_ELSE")]
    assert schema_write_privileges(database="DB", schema="S", **auth)["create_table"] is False


def test_grants_of_a_role_that_differs_only_in_case_are_not_this_roles(snowflake_stack):
    """``ANALYST`` and ``"analyst"`` are two roles. Mutation: fold the case of the
    grantee again and each role collects the other's grant."""
    snowflake_stack.cur.description = [("privilege",), ("grantee_name",)]
    snowflake_stack.cur.fetchall.return_value = [
        ("CREATE TABLE", "ANALYST"),
        ("create materialized view", "analyst"),
    ]
    auth = dict(account="xy12345", user="U", private_key_path=snowflake_stack.key)
    quoted = schema_write_privileges(database="DB", schema="S", role='"analyst"', **auth)
    assert quoted == {"create_table": False, "create_materialized_view": True}
    for bare in ("ANALYST", "analyst"):
        got = schema_write_privileges(database="DB", schema="S", role=bare, **auth)
        assert got == {"create_table": True, "create_materialized_view": False}


def test_list_roles_uses_grants_to_user(snowflake_stack):
    snowflake_stack.cur.description = [("role",)]
    snowflake_stack.cur.fetchall.return_value = [("PUBLIC",), ("ANALYST",)]
    names = list_roles(
        account="xy12345",
        user="ANALYST",
        private_key_path=snowflake_stack.key,
    )
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert "warehouse" not in kwargs
    assert "role" not in kwargs
    sql = snowflake_stack.cur.execute.call_args[0][0]
    assert sql.startswith("SHOW GRANTS TO USER")
    assert "ANALYST" in sql
    assert names == ["ANALYST", "PUBLIC"]


def test_missing_extra_names_install(monkeypatch, tmp_path):
    def boom(name: str):
        raise ImportError("simulated missing extra")

    monkeypatch.setattr(
        "factcat.warehouses.snowflake.importlib.import_module", boom
    )
    with pytest.raises(ImportError, match=r"factcat\[snowflake\]"):
        _load_snowflake()
    key = tmp_path / "rsa_key.p8"
    key.write_text("-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n", encoding="utf-8")
    adapter = _adapter(private_key_path=str(key))
    with pytest.raises(ImportError, match=r"factcat\[snowflake\]"):
        adapter.run("SELECT 1")


def test_can_run_statement_selects_one_on_the_chosen_warehouse_and_role(snowflake_stack):
    """The zero-byte analogue of BigQuery's jobs.create probe."""
    snowflake_stack.cur.description = [("fc_role",), ("fc_wh",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", "COMPUTE_WH")]
    got = can_run_statement(
        account="xy12345",
        user="ANALYST",
        warehouse="COMPUTE_WH",
        private_key_path=snowflake_stack.key,
        role="ANALYST",
    )
    kwargs = snowflake_stack.connector.connect.call_args.kwargs
    assert kwargs["warehouse"] == "COMPUTE_WH" and kwargs["role"] == "ANALYST"
    sqls = [c[0][0] for c in snowflake_stack.cur.execute.call_args_list]
    assert sqls[0] == "ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS = 1"
    assert sqls[1].startswith("SELECT CURRENT_ROLE()")
    assert got == {"role": "ANALYST", "warehouse": "COMPUTE_WH"}


def test_can_run_statement_refusal_is_an_adapter_error(snowflake_stack):
    snowflake_stack.cur.execute.side_effect = RuntimeError("No active warehouse selected")
    with pytest.raises(AdapterError, match="No active warehouse"):
        can_run_statement(
            account="xy12345",
            user="ANALYST",
            warehouse="COMPUTE_WH",
            private_key_path=snowflake_stack.key,
        )
    assert snowflake_stack.ctx.close.called


def test_can_run_statement_needs_a_warehouse(snowflake_stack):
    with pytest.raises(ValueError, match="warehouse"):
        can_run_statement(account="xy12345", user="U", private_key_path=snowflake_stack.key)


def test_can_run_statement_refuses_a_session_with_no_warehouse(snowflake_stack):
    """A role without USAGE still connects; the warehouse just never binds.

    Snowflake opens the session with ``CURRENT_WAREHOUSE()`` NULL and still
    answers ``CURRENT_ROLE()``, so a probe that only checks the statement ran
    would say ok for a role that cannot run a single query.

    Mutation: drop the warehouse read-back; this goes green-to-red.
    """
    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", None)]
    with pytest.raises(WarehouseNotUsable, match="no USAGE on warehouse COMPUTE_WH"):
        can_run_statement(
            account="xy12345",
            user="ANALYST",
            warehouse="COMPUTE_WH",
            private_key_path=snowflake_stack.key,
            role="ANALYST",
        )


def test_can_run_statement_refuses_a_fallback_to_another_warehouse(snowflake_stack):
    """A user DEFAULT_WAREHOUSE that binds instead is not the chosen one."""
    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", "DEFAULT_WH")]
    with pytest.raises(WarehouseNotUsable, match="warehouse DEFAULT_WH"):
        can_run_statement(
            account="xy12345",
            user="ANALYST",
            warehouse="COMPUTE_WH",
            private_key_path=snowflake_stack.key,
        )


def test_can_run_statement_matches_a_quoted_or_lower_case_pick(snowflake_stack):
    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", "COMPUTE_WH")]
    for picked in ('"COMPUTE_WH"', "compute_wh"):
        got = can_run_statement(
            account="xy12345",
            user="ANALYST",
            warehouse=picked,
            private_key_path=snowflake_stack.key,
        )
        assert got["warehouse"] == "COMPUTE_WH"


def test_can_run_statement_keeps_a_quoted_name_case_sensitive(snowflake_stack):
    """``"my_wh"`` and ``MY_WH`` are two warehouses; a fallback to one is not the other.

    Mutation: fold the case of quoted names again; this goes green-to-red.
    """
    snowflake_stack.cur.description = [("FC_ROLE",), ("FC_WH",)]
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", "MY_WH")]
    with pytest.raises(WarehouseNotUsable, match="warehouse MY_WH"):
        can_run_statement(
            account="xy12345",
            user="ANALYST",
            warehouse='"my_wh"',
            private_key_path=snowflake_stack.key,
        )
    snowflake_stack.cur.fetchall.return_value = [("ANALYST", "my_wh")]
    got = can_run_statement(
        account="xy12345",
        user="ANALYST",
        warehouse='"my_wh"',
        private_key_path=snowflake_stack.key,
    )
    assert got["warehouse"] == "my_wh"


def test_automatic_clustering_is_unknown_unless_snowflake_says_on_or_off():
    """SHOW OBJECTS has no automatic_clustering column, and SHOW TABLES shows it only
    when the account has the feature; an unread value must not read as off.

    Mutation: map anything but ON to False (the old rule) -> red.
    """
    from factcat.warehouses.snowflake import _sf_relation

    def auto(value):
        return _sf_relation(name="EVENTS", kind="table", cluster_by="LINEAR(event_name)",
                            automatic_clustering=value)["automatic_clustering"]

    assert auto("ON") is True
    assert auto("OFF") is False
    assert auto(None) is None
    assert auto("") is None


def _show_answers(snowflake_stack, answers):
    """Each statement gets the (columns, rows) its leading words name; unnamed ones get none."""
    state = {}

    def execute(sql, *args, **kwargs):
        cols, rows = next(
            (a for prefix, a in answers.items() if sql.startswith(prefix)), ([], [])
        )
        state["cols"], state["rows"] = cols, rows

    snowflake_stack.cur.execute.side_effect = execute
    type(snowflake_stack.cur).description = property(
        lambda _self: [(c,) for c in state.get("cols", [])]
    )
    snowflake_stack.cur.fetchall.side_effect = lambda: state.get("rows", [])


def _list_columns(snowflake_stack):
    from factcat.warehouses.snowflake import list_columns

    return list_columns(
        account="xy12345", user="ANALYST", database="ANALYTICS", schema="MARTS",
        table="EVENTS", private_key_path=snowflake_stack.key,
    )


def test_a_tables_automatic_clustering_is_read_from_show_tables(snowflake_stack):
    """SHOW OBJECTS has no automatic_clustering column, so the relation is read from
    SHOW TABLES, where a suspended table says OFF (seen on a live account).

    Mutation: read the relation from SHOW OBJECTS only -> None, red.
    """
    _show_answers(snowflake_stack, {
        "DESCRIBE": (["name", "type"], [("EVENT_NAME", "VARCHAR(16777216)")]),
        "SHOW TABLES": (["name", "kind", "cluster_by", "automatic_clustering"],
                        [("EVENTS", "TABLE", "LINEAR(event_name)", "OFF")]),
        "SHOW OBJECTS": (["name", "kind", "cluster_by"],
                         [("EVENTS", "TABLE", "LINEAR(event_name)")]),
    })
    rel = _list_columns(snowflake_stack)["relation"]
    assert rel["kind"] == "table"
    assert rel["clustering"] == ["event_name"]
    assert rel["automatic_clustering"] is False


def test_a_view_is_still_found_through_show_objects(snowflake_stack):
    """SHOW TABLES lists no views; the view's kind comes from SHOW OBJECTS and its
    automatic clustering stays unknown.

    Mutation: drop the SHOW OBJECTS fallback -> the view reads as a table, red.
    """
    _show_answers(snowflake_stack, {
        "DESCRIBE": (["name", "type"], [("EVENT_NAME", "VARCHAR(16777216)")]),
        "SHOW TABLES": (["name", "kind"], []),
        "SHOW OBJECTS": (["name", "kind", "cluster_by"], [("EVENTS", "VIEW", "")]),
    })
    rel = _list_columns(snowflake_stack)["relation"]
    assert rel["kind"] == "view"
    assert rel["automatic_clustering"] is None


def test_table_stats_quotes_its_like_pattern_once(snowflake_stack):
    """`_sql_like` already returns a quoted literal; quoting it again sent
    LIKE ''EVENTS'', a syntax error on a live account.

    Mutation: wrap the pattern in quotes again -> red.
    """
    from factcat.warehouses.snowflake import table_stats

    snowflake_stack.cur.description = [("name",), ("kind",), ("rows",), ("bytes",), ("comment",)]
    snowflake_stack.cur.fetchall.return_value = [("EVENTS", "TABLE", 3, 1024, "")]
    got = table_stats(account="xy12345", user="ANALYST", database="ANALYTICS",
                      schema="MARTS", table="EVENTS", private_key_path=snowflake_stack.key)
    sql = snowflake_stack.cur.execute.call_args[0][0]
    assert "LIKE 'EVENTS' IN SCHEMA" in sql, sql
    assert got["rows"] == 3 and got["bytes"] == 1024
