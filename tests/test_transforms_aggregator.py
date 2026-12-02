"""Aggregator (SPEC §3.3), executed in DuckDB.

    sale  region  channel  amount  units
    S1    north   web      10.00   1
    S2    north   web       5.50   2
    S3    north   shop      NULL   3
    S4    south   web       7.00   NULL
    S5    NULL    shop      2.00   4
    S6    south   web       NULL   NULL

Aggregates skip NULLs in PowerCenter and in SQL; a group whose inputs are all NULL sums to NULL.
A NULL group key forms its own group.
"""

from __future__ import annotations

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
    sorted_rows,
    transformation,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

SALES = Table(
    "SRC_SALES",
    (
        Col("SALE_ID", "varchar2", 20),
        Col("REGION_CD", "varchar2", 10),
        Col("CHANNEL", "varchar2", 10),
        Col("AMOUNT", "number(p,s)", 10, 2),
        Col("UNITS", "number(p,s)", 10, 0),
    ),
)
SALES_DDL = (
    "sale_id varchar, region_cd varchar, channel varchar, amount decimal(10,2), units integer"
)
SALE_ROWS = [
    ("S1", "north", "web", Decimal("10.00"), 1),
    ("S2", "north", "web", Decimal("5.50"), 2),
    ("S3", "north", "shop", None, 3),
    ("S4", "south", "web", Decimal("7.00"), None),
    ("S5", None, "shop", Decimal("2.00"), 4),
    ("S6", "south", "web", None, None),
]
TABLES = {"landing.src_sales": (SALES_DDL, SALE_ROWS)}
EMPTY = {"landing.src_sales": (SALES_DDL, [])}

INPUTS = [
    inp("SALE_ID", "string", 20),
    inp("AMOUNT", "decimal", 10, 2),
    inp("UNITS", "decimal", 10, 0),
]
ATTRIBUTES = {
    "Cache Directory": "$PMCacheDir",
    "Tracing Level": "Normal",
    "Sorted Input": "NO",
    "Transformation Scope": "All Input",
}


def aggregate(
    measures: dict[str, str],
    groups: tuple[str, ...] = ("REGION_CD",),
    extra_ports: tuple = (),
    tables=TABLES,
    inputs: dict | None = None,
    group_ports: list | None = None,
    input_ports: list | None = None,
):
    """Convert SQ -> AGG_SALES -> target and run it. Returns (result, query)."""
    ports = list(group_ports) if group_ports is not None else []
    ports += [group_by(g, "string", 10) for g in groups] if group_ports is None else []
    ports += [agg(name, text) for name, text in measures.items()]
    ports += list(extra_ports)
    ports += input_ports if input_ports is not None else INPUTS
    # target: one column per output port; numeric ports land in a double, the rest in a varchar
    cols = [
        Col(p.name, "double", 15) if p.datatype == "decimal" else Col(p.name, "varchar2", 20)
        for p in ports
        if "OUTPUT" in p.porttype
    ]
    target = Table("TGT_SALES_SUMMARY", tuple(cols), owner=None, dbd=None)
    step = transformation("AGG_SALES", "Aggregator", ports, ATTRIBUTES)
    xml = linear_folder([Step(step, inputs=inputs or {})], source=SALES, target=target)
    result = convert(parse_string(xml))
    assert len(result.models) == 1
    return result, run_model(result.models[0].sql, tables)


def no_problems(result) -> None:
    assert not issues_matching(result.issues, level="error"), describe(result.issues)
    assert not issues_matching(result.issues, level="warning"), describe(result.issues)


# --------------------------------------------------------------------------------------
# group by one port: every aggregate function
# --------------------------------------------------------------------------------------

MEASURES = {
    "TOTAL": "SUM(AMOUNT)",
    "N_ROWS": "COUNT(*)",
    "N_AMOUNT": "COUNT(AMOUNT)",
    "MIN_AMT": "MIN(AMOUNT)",
    "MAX_AMT": "MAX(AMOUNT)",
    "AVG_AMT": "AVG(AMOUNT)",
    "UNITS_TOTAL": "SUM(UNITS)",
}
BY_REGION = [
    # region, total, rows, n_amount, min, max, avg, units
    ("north", 15.5, 3, 2, 5.5, 10, 7.75, 6),
    ("south", 7, 2, 1, 7, 7, 7, None),  # both UNITS are NULL -> SUM is NULL, COUNT(*) still 2
    (None, 2, 1, 1, 2, 2, 2, 4),  # the NULL key is a group of its own
]


def test_group_by_one_port_with_every_aggregate():
    result, query = aggregate(MEASURES)
    assert query.columns == ["region_cd", *[m.lower() for m in MEASURES]]
    assert query.rows == sorted_rows(BY_REGION)
    no_problems(result)
    assert "AGG_NON_AGGREGATE_PORT" not in codes(result.issues)
    assert "AGGREGATE_OUTSIDE_AGGREGATOR" not in codes(result.issues)


@pytest.mark.parametrize(
    ("function", "expected"),
    [
        ("SUM", {"north": 15.5, "south": 7, None: 2}),
        ("MIN", {"north": 5.5, "south": 7, None: 2}),
        ("MAX", {"north": 10, "south": 7, None: 2}),
        ("AVG", {"north": 7.75, "south": 7, None: 2}),
        ("COUNT", {"north": 2, "south": 1, None: 1}),
        ("sum", {"north": 15.5, "south": 7, None: 2}),  # function names are case-insensitive
    ],
)
def test_each_aggregate_function_alone(function, expected):
    result, query = aggregate({"MEASURE": f"{function}(AMOUNT)"})
    assert dict(query.rows) == expected
    no_problems(result)


def test_aggregator_is_one_cte_with_a_group_by():
    result, _ = aggregate({"TOTAL": "SUM(AMOUNT)"})
    sql = result.models[0].sql.lower()
    assert "agg_sales as (" in sql
    assert sql.count("group by") == 1
    query = run_model(result.models[0].sql, TABLES, cte="agg_sales")
    assert sorted(query.columns) == ["region_cd", "total"]  # inputs are not exposed


# --------------------------------------------------------------------------------------
# aggregates over expressions, expressions over aggregates
# --------------------------------------------------------------------------------------


def test_aggregate_over_an_expression():
    measures = {
        # NULL amount takes the else branch -> counted as 0
        "BIG_SALES": "SUM(IIF(AMOUNT > 6, 1, 0))",
        "REVENUE": "SUM(AMOUNT * UNITS)",  # NULL in either factor drops the row from the sum
        "WITH_AMOUNT": "COUNT(IIF(ISNULL(AMOUNT), AMOUNT, 1))",
    }
    result, query = aggregate(measures)
    assert query.rows == sorted_rows(
        [
            ("north", 1, 21, 2),  # 10*1 + 5.5*2
            ("south", 1, None, 1),  # units are NULL everywhere
            (None, 0, 8, 1),
        ]
    )
    no_problems(result)


def test_expression_over_aggregates_is_still_an_aggregate_port():
    measures = {
        "MEAN": "SUM(AMOUNT) / COUNT(AMOUNT)",
        "SPREAD": "MAX(AMOUNT) - MIN(AMOUNT)",
        "ROUNDED": "ROUND(AVG(AMOUNT), 1)",
    }
    result, query = aggregate(measures)
    assert query.rows == sorted_rows(
        [("north", 7.75, 4.5, 7.8), ("south", 7, 0, 7), (None, 2, 0, 2)]
    )
    assert "AGG_NON_AGGREGATE_PORT" not in codes(result.issues), describe(result.issues)
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_aggregate_nested_in_iif():
    ports = (out("LOAD", "IIF(SUM(UNITS) > 5, 'busy', 'quiet')", "string", 10),)
    result, query = aggregate({"N_ROWS": "COUNT(*)"}, extra_ports=ports)
    # south: SUM is NULL -> NULL condition -> else branch
    assert query.rows == sorted_rows(
        [("north", 3, "busy"), ("south", 2, "quiet"), (None, 1, "quiet")]
    )
    assert "AGG_NON_AGGREGATE_PORT" not in codes(result.issues), describe(result.issues)


# --------------------------------------------------------------------------------------
# several group-by ports, renamed inputs
# --------------------------------------------------------------------------------------


def test_group_by_several_ports():
    result, query = aggregate(
        {"TOTAL": "SUM(AMOUNT)", "N_ROWS": "COUNT(*)"}, groups=("REGION_CD", "CHANNEL")
    )
    assert query.columns == ["region_cd", "channel", "total", "n_rows"]
    assert query.rows == sorted_rows(
        [
            ("north", "web", 15.5, 2),
            ("north", "shop", None, 1),
            ("south", "web", 7, 2),
            (None, "shop", 2, 1),
        ]
    )
    no_problems(result)


def test_group_by_port_declared_after_the_aggregates():
    ports = [agg("TOTAL", "SUM(AMOUNT)"), *INPUTS, group_by("CHANNEL", "string", 10)]
    result, query = aggregate({}, group_ports=ports, input_ports=[])
    assert dict((r[1], r[0]) for r in query.rows) == {"web": 22.5, "shop": 2}
    no_problems(result)


def test_group_by_and_aggregate_ports_use_the_aggregators_own_port_names():
    # connectors rename REGION_CD -> AREA and AMOUNT -> AMT
    result, query = aggregate(
        {"TOTAL": "SUM(AMT)", "N_ROWS": "COUNT(*)"},
        group_ports=[group_by("AREA", "string", 10)],
        input_ports=[inp("AMT", "decimal", 10, 2)],
        inputs={"AREA": "REGION_CD", "AMT": "AMOUNT"},
    )
    assert query.columns == ["area", "total", "n_rows"]
    assert query.rows == sorted_rows([("north", 15.5, 3), ("south", 7, 2), (None, 2, 1)])
    no_problems(result)


# --------------------------------------------------------------------------------------
# no group-by ports
# --------------------------------------------------------------------------------------

GLOBAL = {
    "TOTAL": "SUM(AMOUNT)",
    "N_ROWS": "COUNT(*)",
    "N_AMOUNT": "COUNT(AMOUNT)",
    "MIN_AMT": "MIN(AMOUNT)",
    "MAX_AMT": "MAX(AMOUNT)",
    "AVG_AMT": "AVG(AMOUNT)",
}


def test_no_group_by_gives_one_global_row():
    result, query = aggregate(GLOBAL, groups=())
    assert query.rows == [(24.5, 6, 4, 2, 10, 6.125)]
    assert "group by" not in result.models[0].sql.lower()
    no_problems(result)


def test_no_group_by_on_empty_input_still_gives_one_row():
    result, query = aggregate(GLOBAL, groups=(), tables=EMPTY)
    assert query.rows == [(None, 0, 0, None, None, None)]
    no_problems(result)


def test_group_by_on_empty_input_gives_no_rows():
    _, query = aggregate(MEASURES, tables=EMPTY)
    assert query.rows == []


# --------------------------------------------------------------------------------------
# issues
# --------------------------------------------------------------------------------------


def test_non_aggregate_output_port_is_any_value_with_a_warning():
    # PowerCenter returns the value of the last row of the group; SQL has no row order here,
    # so any value of the group is emitted and the port is reported.
    result, query = aggregate(
        {"N_ROWS": "COUNT(*)"}, extra_ports=(out("SOME_SALE", "SALE_ID", "string", 20),)
    )
    by_region = {r[0]: (r[1], r[2]) for r in query.rows}
    assert by_region["north"][0] == 3 and by_region["north"][1] in {"S1", "S2", "S3"}
    assert by_region["south"][0] == 2 and by_region["south"][1] in {"S4", "S6"}
    assert by_region[None] == (1, "S5")
    assert "any_value(" in result.models[0].sql.lower()
    warnings = issues_matching(
        result.issues, level="warning", code="AGG_NON_AGGREGATE_PORT", transformation="AGG_SALES"
    )
    assert [str(w.port).upper() for w in warnings] == ["SOME_SALE"], describe(result.issues)
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_passthrough_port_that_is_not_a_group_by_is_reported_too():
    # INPUT/OUTPUT port without EXPRESSIONTYPE="GROUPBY": one value per group, the last row's
    result, query = aggregate(
        {"N_ROWS": "COUNT(*)"},
        extra_ports=(passthru("CHANNEL", "string", 10),),
        input_ports=[],
    )
    by_region = {r[0]: (r[1], r[2]) for r in query.rows}
    assert by_region["north"][0] == 3 and by_region["north"][1] in {"web", "shop"}
    assert by_region["south"] == (2, "web")
    assert by_region[None] == (1, "shop")
    warnings = issues_matching(result.issues, level="warning", code="AGG_NON_AGGREGATE_PORT")
    assert [str(w.port).upper() for w in warnings] == ["CHANNEL"], describe(result.issues)


def test_non_aggregate_port_without_group_by_still_gives_one_row():
    result, query = aggregate(
        {"N_ROWS": "COUNT(*)"}, groups=(), extra_ports=(out("SOME_SALE", "SALE_ID", "string", 20),)
    )
    assert len(query.rows) == 1
    assert query.rows[0][0] == 6
    assert query.rows[0][1] in {"S1", "S2", "S3", "S4", "S5", "S6"}
    assert issues_matching(result.issues, level="warning", code="AGG_NON_AGGREGATE_PORT")


def test_filter_after_an_aggregator_acts_on_the_aggregated_rows():
    agg_step = transformation(
        "AGG_SALES",
        "Aggregator",
        [group_by("REGION_CD", "string", 10), agg("N_ROWS", "COUNT(*)"), *INPUTS],
        ATTRIBUTES,
    )
    fil = transformation(
        "FIL_BUSY",
        "Filter",
        [io("REGION_CD", "string", 10), io("N_ROWS", "decimal", 10, 0)],
        {"Filter Condition": "N_ROWS > 1"},
    )
    target = Table(
        "TGT_BUSY", (Col("REGION_CD", "varchar2", 10), Col("N_ROWS", "number(p,s)", 10, 0))
    )
    result = convert(parse_string(linear_folder([agg_step, fil], source=SALES, target=target)))
    assert run_model(result.models[0].sql, TABLES).rows == [("north", 3), ("south", 2)]
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def outside_xml(kind: str) -> str:
    ports = [io("SALE_ID", "string", 20), io("AMOUNT", "decimal", 10, 2)]
    target = Table("TGT_OUTSIDE", (Col("SALE_ID", "varchar2", 20), Col("AMOUNT", "double", 15)))
    if kind == "Expression":
        ports = [io("SALE_ID", "string", 20), inp("AMOUNT", "decimal", 10, 2)]
        ports.append(out("TOTAL", "SUM(AMOUNT)", "decimal", 18, 2))
        step = transformation("EXP_WRONG", "Expression", ports)
        target = Table("TGT_OUTSIDE", (Col("SALE_ID", "varchar2", 20), Col("TOTAL", "double", 15)))
    else:
        step = transformation("FIL_WRONG", "Filter", ports, {"Filter Condition": "COUNT(*) > 1"})
    return linear_folder([step], source=SALES, target=target)


@pytest.mark.parametrize(
    ("kind", "instance"), [("Expression", "EXP_WRONG"), ("Filter", "FIL_WRONG")]
)
def test_aggregate_outside_an_aggregator_is_an_error_issue(kind, instance):
    result = convert(parse_string(outside_xml(kind)))  # must not raise
    errors = issues_matching(
        result.issues, level="error", code="AGGREGATE_OUTSIDE_AGGREGATOR", transformation=instance
    )
    assert errors, describe(result.issues)
    assert [m.name for m in result.models] == ["tgt_outside"]


def test_aggregate_outside_an_aggregator_names_the_port():
    result = convert(parse_string(outside_xml("Expression")))
    errors = issues_matching(result.issues, level="error", code="AGGREGATE_OUTSIDE_AGGREGATOR")
    assert {str(e.port).upper() for e in errors} == {"TOTAL"}, describe(result.issues)
