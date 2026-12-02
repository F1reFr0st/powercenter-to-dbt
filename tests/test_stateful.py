"""Variable ports and state between rows (SPEC §3.5), executed in DuckDB.

Per row PowerCenter evaluates input ports, then variable ports top to bottom, then output
ports. Inside a variable port, a variable defined below it (or itself) still holds the value
of the previous row.

Events, in the order the Sorter (ACCT, SEQ_NO ascending) delivers them:

    E1  A  1  10        E3  B  1  5        E6  NULL  1  3   (only in the NULL-key tests;
    E2  A  2  20        E4  B  2  7        E7  NULL  2  4    last unless Null Treated Low)
                        E5  B  3  9

The table is filled in a different order, so a result that is right only by accident of
insertion order fails.
"""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from helpers import (
    Col,
    Step,
    Table,
    agg,
    codes,
    describe,
    group_by,
    inp,
    io,
    issues_matching,
    linear_folder,
    out,
    passthru,
    run_model,
    transformation,
    var,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

EVENTS = Table(
    "SRC_EVENTS",
    (
        Col("EVENT_ID", "varchar2", 20),
        Col("ACCT", "varchar2", 10),
        Col("SEQ_NO", "number(p,s)", 10, 0),
        Col("AMOUNT", "number(p,s)", 10, 2),
    ),
)
DDL = "event_id varchar, acct varchar, seq_no integer, amount decimal(10,2)"
ROWS = [
    ("E4", "B", 2, Decimal("7")),
    ("E1", "A", 1, Decimal("10")),
    ("E5", "B", 3, Decimal("9")),
    ("E3", "B", 1, Decimal("5")),
    ("E2", "A", 2, Decimal("20")),
]
NULL_KEY_ROWS = [("E7", None, 2, Decimal("4")), ("E6", None, 1, Decimal("3"))]
TABLES = {"landing.src_events": (DDL, ROWS)}
TABLES_WITH_NULL_KEYS = {"landing.src_events": (DDL, ROWS + NULL_KEY_ROWS)}

EXP = "EXP_STATE"
BASE = [
    passthru("EVENT_ID", "string", 20),
    passthru("ACCT", "string", 10),
    passthru("SEQ_NO", "decimal", 10, 0),
    passthru("AMOUNT", "decimal", 10, 2),
]


def sorter(null_low: str = "NO", seq_direction: str = "ASCENDING", name: str = "SRT_EVENTS"):
    return transformation(
        name,
        "Sorter",
        [
            io("EVENT_ID", "string", 20, sort_key=False),
            io("ACCT", "string", 10, sort_key=True),
            io("SEQ_NO", "decimal", 10, 0, sort_key=True, sort_direction=seq_direction),
            io("AMOUNT", "decimal", 10, 2, sort_key=False),
        ],
        {
            "Sorter Cache Size": "Auto",
            "Case Sensitive": "YES",
            "Distinct": "NO",
            "Null Treated Low": null_low,
            "Transformation Scope": "All Input",
        },
    )


def target_for(ports) -> Table:
    """EVENT_ID plus one numeric column per pure output port of the expression."""
    cols = [Col("EVENT_ID", "varchar2", 20)]
    cols += [Col(p.name, "number(p,s)", 18, 2) for p in ports if p.porttype == "OUTPUT"]
    return Table("TGT_EVENT_STATE", tuple(cols), owner=None, dbd=None)


def convert_state(ports, steps_before=None, exp_inputs=None):
    """SQ -> [SRT_EVENTS by default] -> EXP_STATE(ports) -> target. Returns the result."""
    exp = transformation(EXP, "Expression", ports, {"Tracing Level": "Normal"})
    before = [sorter()] if steps_before is None else list(steps_before)
    xml = linear_folder(
        [*before, Step(exp, inputs=exp_inputs or {})], source=EVENTS, target=target_for(ports)
    )
    result = convert(parse_string(xml))
    assert len(result.models) == 1
    return result


def column(result, name: str, tables=TABLES) -> list:
    """Values of one output column, listed by event id (E1, E2, ...)."""
    query = run_model(result.models[0].sql, tables)
    assert query.column("event_id") == sorted(r[0] for r in tables["landing.src_events"][1])
    return query.column(name.lower())


def no_errors(result) -> None:
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def cte_names(sql: str) -> list[str]:
    return re.findall(r"(?:\bwith|,)\s*(\w+)\s+as\s*\(", sql, flags=re.IGNORECASE)


# --------------------------------------------------------------------------------------
# current-row values: inline, no window functions
# --------------------------------------------------------------------------------------


def test_variable_defined_above_its_use_is_the_current_row_value():
    ports = [
        *BASE,
        var("v_TWICE", "AMOUNT * 2"),
        var("v_TWICE_PLUS", "v_TWICE + 1"),
        out("RESULT", "v_TWICE_PLUS", "decimal", 18, 2),
    ]
    result = convert_state(ports)
    assert column(result, "RESULT") == [21, 41, 11, 15, 19]
    sql = result.models[0].sql.lower()
    assert "lag(" not in sql and " over " not in sql
    assert not {"LAG_FIRST_ROW", "VAR_ASSIGNED_BEFORE_READ"} & codes(result.issues)
    assert cte_names(result.models[0].sql) == ["sq_src_events", "srt_events", "exp_state", "final"]
    no_errors(result)


def test_output_port_above_the_variable_it_reads_sees_the_current_row():
    # Outputs are evaluated after all variables, wherever they sit in the port list.
    ports = [
        out("RESULT", "v_TWICE + 1", "decimal", 18, 2),
        *BASE,
        var("v_TWICE", "AMOUNT * 2"),
    ]
    result = convert_state(ports)
    assert column(result, "RESULT") == [21, 41, 11, 15, 19]
    assert "lag(" not in result.models[0].sql.lower()
    assert "LAG_FIRST_ROW" not in codes(result.issues)
    no_errors(result)


def test_current_row_variables_need_no_sorter():
    ports = [*BASE, var("v_TWICE", "AMOUNT * 2"), out("RESULT", "v_TWICE", "decimal", 18, 2)]
    result = convert_state(ports, steps_before=[])
    assert column(result, "RESULT") == [20, 40, 10, 14, 18]
    assert "STATEFUL_NO_ORDERING" not in codes(result.issues)
    no_errors(result)


# --------------------------------------------------------------------------------------
# pattern 1: previous-row value through a variable defined below
# --------------------------------------------------------------------------------------

PREVIOUS = [
    *BASE,
    var("v_SEEN", "v_HELD_AMOUNT"),  # v_HELD_AMOUNT is assigned below: still the previous row's
    var("v_DELTA", "AMOUNT - v_HELD_AMOUNT"),
    var("v_HELD_AMOUNT", "AMOUNT", "decimal", 10, 2),
    out("PREVIOUS_AMOUNT", "v_SEEN", "decimal", 10, 2),
    out("DELTA", "v_DELTA", "decimal", 10, 2),
]


def test_reference_to_a_later_variable_is_the_previous_row():
    result = convert_state(PREVIOUS)
    # order: E1 10, E2 20, E3 5, E4 7, E5 9 — the previous row crosses the account boundary
    assert column(result, "PREVIOUS_AMOUNT") == [None, 10, 20, 5, 7]
    assert column(result, "DELTA") == [None, 10, -15, 2, 2]
    assert "lag(" in result.models[0].sql.lower()
    no_errors(result)


def test_first_row_of_a_lag_is_null_and_reported():
    result = convert_state(PREVIOUS)
    notes = issues_matching(result.issues, level="info", code="LAG_FIRST_ROW", transformation=EXP)
    assert notes, describe(result.issues)
    assert "VAR_ASSIGNED_BEFORE_READ" not in codes(result.issues), describe(result.issues)


def test_previous_row_of_a_computed_variable():
    ports = [
        *BASE,
        var("v_SEEN", "v_HELD + 1"),
        var("v_HELD", "AMOUNT * 2"),
        out("RESULT", "v_SEEN", "decimal", 18, 2),
    ]
    result = convert_state(ports)
    assert column(result, "RESULT") == [None, 21, 41, 11, 15]
    no_errors(result)


def test_output_reads_the_current_value_of_a_variable_others_read_as_previous():
    ports = [
        *BASE,
        var("v_SEEN", "v_HELD_AMOUNT"),
        var("v_HELD_AMOUNT", "AMOUNT", "decimal", 10, 2),
        out("PREVIOUS_AMOUNT", "v_SEEN", "decimal", 10, 2),
        out("CURRENT_AMOUNT", "v_HELD_AMOUNT", "decimal", 10, 2),  # output: current row
    ]
    result = convert_state(ports)
    assert column(result, "PREVIOUS_AMOUNT") == [None, 10, 20, 5, 7]
    assert column(result, "CURRENT_AMOUNT") == [10, 20, 5, 7, 9]
    no_errors(result)


# --------------------------------------------------------------------------------------
# pattern 2: counter with reset
# --------------------------------------------------------------------------------------

COUNTER_BELOW = [
    *BASE,
    var("v_RUN", "IIF(ACCT = v_HELD_ACCT, v_RUN + 1, 1)", "decimal", 10, 0),
    var("v_HELD_ACCT", "ACCT", "string", 10, 0),  # below the counter: previous row's account
    out("RUN_NO", "v_RUN", "decimal", 10, 0),
]
COUNTER_ABOVE = [
    *BASE,
    var("v_PREV_ACCT", "ACCT", "string", 10, 0),  # above the counter: already the current row
    var("v_RUN", "IIF(v_PREV_ACCT = ACCT, v_RUN + 1, 1)", "decimal", 10, 0),
    out("RUN_NO", "v_RUN", "decimal", 10, 0),
]


def test_counter_resets_per_group_when_the_previous_key_is_assigned_below():
    result = convert_state(COUNTER_BELOW)
    # A, A, B, B, B -> true numbering inside each account
    assert column(result, "RUN_NO") == [1, 2, 1, 2, 3]
    assert "VAR_ASSIGNED_BEFORE_READ" not in codes(result.issues), describe(result.issues)
    no_errors(result)


def test_counter_needs_a_state_cte_and_the_instance_cte():
    sql = convert_state(COUNTER_BELOW).models[0].sql
    assert cte_names(sql) == [
        "sq_src_events",
        "srt_events",
        "exp_state__state",
        "exp_state",
        "final",
    ]
    assert "row_number()" in sql.lower()


def test_counter_with_null_keys_restarts_on_every_null_row():
    # NULL = NULL is NULL, not true: each NULL-key row starts a new run (PowerCenter too).
    result = convert_state(COUNTER_BELOW)
    assert column(result, "RUN_NO", TABLES_WITH_NULL_KEYS) == [1, 2, 1, 2, 3, 1, 1]


def test_counter_with_another_start_and_step():
    ports = [
        *BASE,
        var("v_RUN", "IIF(ACCT = v_HELD_ACCT, v_RUN + 10, 100)", "decimal", 10, 0),
        var("v_HELD_ACCT", "ACCT", "string", 10, 0),
        out("RUN_NO", "v_RUN", "decimal", 10, 0),
    ]
    result = convert_state(ports)
    assert column(result, "RUN_NO") == [100, 110, 100, 110, 120]
    no_errors(result)


def test_counter_output_port_declared_above_the_variables():
    ports = [
        out("RUN_NO", "v_RUN", "decimal", 10, 0),
        *BASE,
        var("v_RUN", "IIF(ACCT = v_HELD_ACCT, v_RUN + 1, 1)", "decimal", 10, 0),
        var("v_HELD_ACCT", "ACCT", "string", 10, 0),
    ]
    result = convert_state(ports)
    assert column(result, "RUN_NO") == [1, 2, 1, 2, 3]
    no_errors(result)


def test_counter_never_resets_when_the_previous_key_is_assigned_above():
    # Literal semantics: v_PREV_ACCT already holds the current account, so the condition is
    # ACCT = ACCT: always true. The counter is a global running number.
    result = convert_state(COUNTER_ABOVE)
    assert column(result, "RUN_NO") == [1, 2, 3, 4, 5]
    no_errors(result)


def test_counter_assigned_above_resets_only_on_a_null_key():
    # NULL = NULL is not true, so only NULL-key rows restart the count. With the default
    # null ordering they come last: 1..5 for the A and B rows, then 1 and 1.
    result = convert_state(COUNTER_ABOVE)
    assert column(result, "RUN_NO", TABLES_WITH_NULL_KEYS) == [1, 2, 3, 4, 5, 1, 1]


def test_counter_assigned_above_continues_after_null_rows_when_nulls_sort_first():
    # Null Treated Low: E6, E7 first (1, 1); E1 then continues E7's run: 2, 3, 4, 5, 6.
    result = convert_state(COUNTER_ABOVE, steps_before=[sorter(null_low="YES")])
    assert column(result, "RUN_NO", TABLES_WITH_NULL_KEYS) == [2, 3, 4, 5, 6, 1, 1]


def test_variable_assigned_before_read_is_reported_and_still_translated_literally():
    result = convert_state(COUNTER_ABOVE)
    warnings = issues_matching(
        result.issues, level="warning", code="VAR_ASSIGNED_BEFORE_READ", transformation=EXP
    )
    assert warnings, describe(result.issues)
    assert all(w.mapping == "m_SYNTH_WIDGETS" for w in warnings)


def test_lint_also_fires_for_a_comparison_against_the_same_input_port():
    # The name says nothing about "previous", but the variable's only use is a comparison with
    # the port it was just assigned from: 0 for every non-NULL key, the else branch for NULL.
    ports = [
        *BASE,
        var("v_KEY", "ACCT", "string", 10, 0),
        var("v_CHANGED", "IIF(v_KEY = ACCT, 0, 1)", "decimal", 1, 0),
        out("IS_CHANGED", "v_CHANGED", "decimal", 1, 0),
    ]
    result = convert_state(ports)
    assert column(result, "IS_CHANGED", TABLES_WITH_NULL_KEYS) == [0, 0, 0, 0, 0, 1, 1]
    assert issues_matching(
        result.issues, level="warning", code="VAR_ASSIGNED_BEFORE_READ", transformation=EXP
    ), describe(result.issues)
    no_errors(result)


def test_flag_for_a_changed_key_works_when_assigned_below():
    # the correct form of the same idea: 1 on the first row of each account
    ports = [
        *BASE,
        var("v_CHANGED", "IIF(v_KEY = ACCT, 0, 1)", "decimal", 1, 0),
        var("v_KEY", "ACCT", "string", 10, 0),
        out("IS_CHANGED", "v_CHANGED", "decimal", 1, 0),
    ]
    result = convert_state(ports)
    assert column(result, "IS_CHANGED") == [1, 0, 1, 0, 0]
    assert "VAR_ASSIGNED_BEFORE_READ" not in codes(result.issues), describe(result.issues)
    no_errors(result)


# --------------------------------------------------------------------------------------
# ordering context
# --------------------------------------------------------------------------------------


def test_ordering_is_traced_through_a_filter_and_a_renaming_expression():
    fil = transformation(
        "FIL_EVENTS",
        "Filter",
        [
            io("EVENT_ID", "string", 20),
            io("ACCT", "string", 10),
            io("SEQ_NO", "decimal", 10, 0),
            io("AMOUNT", "decimal", 10, 2),
        ],
        {"Filter Condition": "AMOUNT != 5"},  # drops E3
    )
    rename = transformation(
        "EXP_RENAME",
        "Expression",
        [
            passthru("EVENT_ID", "string", 20),
            passthru("ACCOUNT", "string", 10),
            passthru("STEP", "decimal", 10, 0),
            passthru("AMOUNT", "decimal", 10, 2),
        ],
    )
    ports = [
        passthru("EVENT_ID", "string", 20),
        passthru("ACCOUNT", "string", 10),
        passthru("AMOUNT", "decimal", 10, 2),
        passthru("STEP", "decimal", 10, 0),
        var("v_RUN", "IIF(ACCOUNT = v_HELD, v_RUN + 1, 1)", "decimal", 10, 0),
        var("v_SEEN", "v_HELD_AMOUNT"),
        var("v_HELD", "ACCOUNT", "string", 10, 0),
        var("v_HELD_AMOUNT", "AMOUNT", "decimal", 10, 2),
        out("RUN_NO", "v_RUN", "decimal", 10, 0),
        out("PREVIOUS_AMOUNT", "v_SEEN", "decimal", 10, 2),
    ]
    before = [sorter(), fil, Step(rename, inputs={"ACCOUNT": "ACCT", "STEP": "SEQ_NO"})]
    result = convert_state(ports, steps_before=before)
    query = run_model(result.models[0].sql, TABLES)
    assert query.column("event_id") == ["E1", "E2", "E4", "E5"]
    # the sort keys ACCT, SEQ_NO are called ACCOUNT, STEP here
    assert query.column("run_no") == [1, 2, 1, 2]
    assert query.column("previous_amount") == [None, 10, 20, 7]
    assert "STATEFUL_NO_ORDERING" not in codes(result.issues), describe(result.issues)
    no_errors(result)


def test_descending_sort_key_reverses_the_previous_row():
    result = convert_state(PREVIOUS, steps_before=[sorter(seq_direction="DESCENDING")])
    # order: E2 (A,2), E1 (A,1), E5 (B,3), E4 (B,2), E3 (B,1)
    assert column(result, "PREVIOUS_AMOUNT") == [20, None, 7, 9, 10]
    no_errors(result)


@pytest.mark.parametrize(
    ("null_low", "expected"),
    [
        # nulls high: E1 E2 E3 E4 E5 E6 E7
        ("NO", [None, 10, 20, 5, 7, 9, 3]),
        # nulls low: E6 E7 E1 E2 E3 E4 E5
        ("YES", [4, 10, 20, 5, 7, None, 3]),
    ],
)
def test_null_treated_low_decides_where_null_keys_sort(null_low, expected):
    result = convert_state(PREVIOUS, steps_before=[sorter(null_low=null_low)])
    assert column(result, "PREVIOUS_AMOUNT", TABLES_WITH_NULL_KEYS) == expected
    sql = result.models[0].sql.lower()
    assert ("nulls first" in sql) if null_low == "YES" else ("nulls last" in sql)


def test_nearest_sorter_wins():
    # sorted by (ACCT, SEQ_NO), then sorted again by (ACCT, SEQ_NO descending):
    # the second Sorter's order is what the expression sees
    first = sorter()
    second = sorter(seq_direction="DESCENDING", name="SRT_AGAIN")
    result = convert_state(PREVIOUS, steps_before=[first, second])
    assert column(result, "PREVIOUS_AMOUNT") == [20, None, 7, 9, 10]


# --------------------------------------------------------------------------------------
# things that cannot be translated
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("ports", [PREVIOUS, COUNTER_BELOW], ids=["lag", "counter"])
def test_stateful_variable_without_a_sorter_is_an_error_and_still_parses(ports):
    result = convert_state(ports, steps_before=[])  # must not raise
    errors = issues_matching(
        result.issues, level="error", code="STATEFUL_NO_ORDERING", transformation=EXP
    )
    assert errors, describe(result.issues)
    assert "order by 1" in result.models[0].sql.lower()
    query = run_model(result.models[0].sql, TABLES)  # DuckDB accepts the SQL
    assert query.column("event_id") == ["E1", "E2", "E3", "E4", "E5"]


LAG_ONLY = [
    passthru("EVENT_ID", "string", 20),
    passthru("AMOUNT", "decimal", 10, 2),
    var("v_SEEN", "v_HELD_AMOUNT"),
    var("v_HELD_AMOUNT", "AMOUNT", "decimal", 10, 2),
    out("PREVIOUS_AMOUNT", "v_SEEN", "decimal", 10, 2),
]


def test_sort_key_dropped_on_the_way_is_an_error():
    # The Expression between the Sorter and the stateful one passes only EVENT_ID and AMOUNT
    # on: the keys ACCT and SEQ_NO cannot be traced to the stateful instance (§3.5).
    narrow = transformation(
        "EXP_NARROW",
        "Expression",
        [passthru("EVENT_ID", "string", 20), passthru("AMOUNT", "decimal", 10, 2)],
    )
    result = convert_state(LAG_ONLY, steps_before=[sorter(), narrow])
    assert issues_matching(
        result.issues, level="error", code="STATEFUL_NO_ORDERING", transformation=EXP
    ), describe(result.issues)
    run_model(result.models[0].sql, TABLES)  # still parses


def test_sort_key_replaced_by_a_computed_port_of_the_same_name_is_an_error():
    # EXP_FLIP outputs a port called SEQ_NO, but it is `0 - <the sorted SEQ_NO>`, not a
    # pass-through. Ordering by it would silently reverse the rows inside each account.
    flip = transformation(
        "EXP_FLIP",
        "Expression",
        [
            passthru("EVENT_ID", "string", 20),
            passthru("ACCT", "string", 10),
            inp("SEQ_IN", "decimal", 10, 0),
            out("SEQ_NO", "0 - SEQ_IN", "decimal", 10, 0),
            passthru("AMOUNT", "decimal", 10, 2),
        ],
    )
    before = [sorter(), Step(flip, inputs={"SEQ_IN": "SEQ_NO"})]
    result = convert_state(PREVIOUS, steps_before=before)
    assert issues_matching(
        result.issues, level="error", code="STATEFUL_NO_ORDERING", transformation=EXP
    ), describe(result.issues)


def test_sort_key_not_wired_into_the_stateful_expression_itself():
    # SPEC? The keys reach the upstream CTE but are not connected to the Expression. §3.5 says
    # keys are traced "to the current instance"; ordering by the upstream columns gives the
    # right rows too. Either an error or the correct result is accepted, never a wrong order.
    result = convert_state(LAG_ONLY)
    if not issues_matching(result.issues, level="error", code="STATEFUL_NO_ORDERING"):
        assert column(result, "PREVIOUS_AMOUNT") == [None, 10, 20, 5, 7]


def test_ordering_does_not_survive_an_aggregator():
    # An Aggregator is not row-preserving: the Sorter above it no longer orders its output.
    aggregator = transformation(
        "AGG_EVENTS",
        "Aggregator",
        [
            group_by("EVENT_ID", "string", 20),
            group_by("ACCT", "string", 10),
            group_by("SEQ_NO", "decimal", 10, 0),
            agg("AMOUNT", "SUM(AMOUNT_IN)", "decimal", 10, 2),
            inp("AMOUNT_IN", "decimal", 10, 2),
        ],
    )
    before = [sorter(), Step(aggregator, inputs={"AMOUNT_IN": "AMOUNT"})]
    result = convert_state(PREVIOUS, steps_before=before)
    assert issues_matching(result.issues, level="error", code="STATEFUL_NO_ORDERING"), describe(
        result.issues
    )


UNSUPPORTED = {
    "running-sum": "v_STATE + AMOUNT",
    "condition-reads-itself": "IIF(v_STATE > 2, 1, v_STATE + 1)",
    "running-max": "IIF(AMOUNT > v_STATE, AMOUNT, v_STATE)",
}


@pytest.mark.parametrize("expression", list(UNSUPPORTED.values()), ids=list(UNSUPPORTED))
def test_unsupported_stateful_shape_is_an_error_and_the_port_is_null(expression):
    ports = [
        *BASE,
        var("v_STATE", expression, "decimal", 18, 2),
        out("STATE_OUT", "v_STATE", "decimal", 18, 2),
        out("PLAIN_OUT", "AMOUNT + 1", "decimal", 18, 2),
    ]
    result = convert_state(ports)  # must not raise
    errors = issues_matching(
        result.issues, level="error", code="STATEFUL_VARIABLE", transformation=EXP
    )
    assert errors, describe(result.issues)
    assert all(e.mapping == "m_SYNTH_WIDGETS" for e in errors)
    # never a wrong number that looks right: the port is NULL, the rest of the model works
    assert column(result, "STATE_OUT") == [None] * 5
    assert column(result, "PLAIN_OUT") == [11, 21, 6, 8, 10]


# --------------------------------------------------------------------------------------
# counter before the first reset (§3.5): a numeric variable starts at 0, not at <start>
# --------------------------------------------------------------------------------------


def counter(condition: str, step: str = "5", start: str = "100", prev_above: bool = False):
    held = var("v_HELD_ACCT", "ACCT", "string", 10, 0)
    run = var("v_RUN", f"IIF({condition}, v_RUN + {step}, {start})", "decimal", 10, 0)
    variables = [held, run] if prev_above else [run, held]
    return [*BASE, *variables, out("RUN_NO", "v_RUN", "decimal", 10, 0)]


def test_counter_whose_condition_is_true_on_the_first_row_starts_from_zero():
    # AMOUNT > 6 is true for E1 and E2: PowerCenter computes 0 + 5, 5 + 5. E3 (amount 5)
    # resets to 100, and only from there the run continues 105, 110.
    result = convert_state(counter("AMOUNT > 6"))
    assert column(result, "RUN_NO") == [5, 10, 100, 105, 110]
    no_errors(result)


def test_counter_that_never_resets_never_reaches_its_start_value():
    result = convert_state(counter("AMOUNT > 0"))
    assert column(result, "RUN_NO") == [5, 10, 15, 20, 25]
    no_errors(result)


def test_counter_assigned_above_with_start_different_from_step():
    # the "previous" key is assigned above the counter, so the condition is ACCT = ACCT:
    # true from the very first row -> 5, 10, ... and 100 only on the NULL-key rows (last)
    ports = counter("v_HELD_ACCT = ACCT", prev_above=True)
    result = convert_state(ports)
    assert column(result, "RUN_NO", TABLES_WITH_NULL_KEYS) == [5, 10, 15, 20, 25, 100, 100]


def test_counter_assigned_above_continues_from_start_after_a_reset():
    # nulls first: E6 100, E7 100, then E1 continues E7's run: 105 ... 125
    ports = counter("v_HELD_ACCT = ACCT", prev_above=True)
    result = convert_state(ports, steps_before=[sorter(null_low="YES")])
    assert column(result, "RUN_NO", TABLES_WITH_NULL_KEYS) == [105, 110, 115, 120, 125, 100, 100]


def test_counter_whose_condition_is_false_on_the_first_row_starts_at_start():
    # E1 has amount 10: not < 10 -> 100; E2 (20) -> 100; E3 5 -> 105; E4 7 -> 110; E5 9 -> 115
    result = convert_state(counter("AMOUNT < 10"))
    assert column(result, "RUN_NO") == [100, 100, 105, 110, 115]


def test_counter_with_start_equal_to_step_is_unchanged():
    result = convert_state(counter("AMOUNT > 6", step="1", start="1"))
    assert column(result, "RUN_NO") == [1, 2, 1, 2, 3]


@pytest.mark.parametrize(
    ("step", "start"),
    [("AMOUNT", "1"), ("1", "SEQ_NO"), ("SEQ_NO", "AMOUNT"), ("1", "1 + SEQ_NO")],
    ids=["port-step", "port-start", "both-ports", "expression-start"],
)
def test_counter_with_non_literal_step_or_start_is_not_supported(step, start):
    result = convert_state(counter("ACCT = v_HELD_ACCT", step=step, start=start))
    errors = issues_matching(
        result.issues, level="error", code="STATEFUL_VARIABLE", transformation=EXP
    )
    assert errors, describe(result.issues)
    assert column(result, "RUN_NO") == [None] * 5


# --------------------------------------------------------------------------------------
# ORDERING_TIES (§2.1): one info per stateful Expression
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize("ports", [PREVIOUS, COUNTER_BELOW, COUNTER_ABOVE], ids=["lag", "c1", "c2"])
def test_stateful_expression_reports_ordering_ties_once(ports):
    result = convert_state(ports)
    notes = issues_matching(result.issues, level="info", code="ORDERING_TIES")
    assert len(notes) == 1, describe(result.issues)
    assert str(notes[0].transformation).upper() == EXP


def test_expression_without_state_does_not_report_ordering_ties():
    ports = [*BASE, var("v_TWICE", "AMOUNT * 2"), out("RESULT", "v_TWICE", "decimal", 18, 2)]
    assert "ORDERING_TIES" not in codes(convert_state(ports).issues)


def test_stateful_conversion_is_deterministic():
    first = convert_state(COUNTER_BELOW)
    second = convert_state(COUNTER_BELOW)
    assert first.models[0].sql == second.models[0].sql
    assert describe(first.issues) == describe(second.issues)
