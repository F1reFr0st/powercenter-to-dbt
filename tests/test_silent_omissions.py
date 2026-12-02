"""Things the converter must report instead of dropping silently (SPEC §2.1, block
"Added after the stage-3 review"), and reserved words used as identifiers.

Each group checks that the code fires where it should and, just as important, that it does
not fire where nothing is lost.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from helpers import (
    WIDGET_COPY,
    WIDGET_ROWS,
    WIDGET_TABLES,
    WIDGETS,
    Col,
    MappingBuilder,
    P,
    Step,
    Table,
    agg,
    codes,
    describe,
    eval_sql,
    folder_xml,
    group_by,
    inp,
    io,
    issues_matching,
    linear_folder,
    master,
    out,
    passthru,
    run_model,
    sorted_rows,
    transformation,
    var,
)
from pc2dbt.convert import convert
from pc2dbt.dialect import DuckDBDialect
from pc2dbt.expr import parse, render
from pc2dbt.parser import parse_string
from test_transforms_joiner import TABLES as JOIN_TABLES
from test_transforms_joiner import join_xml

SQ = "SQ_SRC_WIDGETS"


def convert_xml(xml: str):
    return convert(parse_string(xml))


def only_model(result):
    assert len(result.models) == 1, [m.name for m in result.models]
    return result.models[0]


def no_errors(result) -> None:
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


# --------------------------------------------------------------------------------------
# TRANSFORMATION_NOT_FOUND
# --------------------------------------------------------------------------------------

DOUBLED = Table(
    "TGT_DOUBLED",
    (Col("WIDGET_ID", "varchar2", 20), Col("DOUBLED", "number(p,s)", 12, 0)),
    owner=None,
    dbd=None,
)


def missing_definition_xml(with_healthy_target: bool = False) -> str:
    """SQ -> EXP_SHARED -> TGT_DOUBLED, where EXP_SHARED is an INSTANCE without a
    TRANSFORMATION element (what a reusable or shortcut object looks like in a partial export)."""
    mb = MappingBuilder("m_SYNTH_MISSING")
    mb.source(WIDGETS)
    mb.instance("EXP_SHARED", "EXP_SHARED_DEFINITION", "Expression")
    mb.link(SQ, "EXP_SHARED", {"WIDGET_ID": "WIDGET_ID", "QTY": "IN_QTY"})
    mb.target(DOUBLED, "EXP_SHARED")
    targets = [DOUBLED]
    if with_healthy_target:
        mb.target(WIDGET_COPY, SQ)
        targets.append(WIDGET_COPY)
    return folder_xml([WIDGETS], targets, [mb])


def test_instance_without_a_definition_is_an_error_issue():
    result = convert_xml(missing_definition_xml())  # must not raise
    errors = issues_matching(
        result.issues, level="error", code="TRANSFORMATION_NOT_FOUND", transformation="EXP_SHARED"
    )
    assert len(errors) == 1, describe(result.issues)
    assert errors[0].mapping == "m_SYNTH_MISSING"
    assert [m.name for m in result.models] == ["tgt_doubled"]


def test_placeholder_for_a_missing_definition_runs_and_exposes_null_columns():
    result = convert_xml(missing_definition_xml())
    query = run_model(only_model(result).sql, WIDGET_TABLES)  # DuckDB accepts the SQL
    assert query.columns == ["widget_id", "doubled"]
    assert query.types == ["VARCHAR", "DECIMAL(12,0)"]
    # nothing may look like data: every value coming from the placeholder is NULL
    assert all(value is None for row in query.rows for value in row)
    # the placeholder is a CTE named after the instance, exposing what the consumer reads
    placeholder = run_model(only_model(result).sql, WIDGET_TABLES, cte="exp_shared")
    assert sorted(placeholder.columns) == ["doubled", "widget_id"]


def test_missing_definition_does_not_disturb_other_targets_of_the_mapping():
    result = convert_xml(missing_definition_xml(with_healthy_target=True))
    models = {m.name: m for m in result.models}
    assert set(models) == {"tgt_doubled", "tgt_widget_copy"}
    assert run_model(models["tgt_widget_copy"].sql, WIDGET_TABLES).rows == sorted_rows(WIDGET_ROWS)
    errors = issues_matching(result.issues, level="error")
    assert {e.code for e in errors} == {"TRANSFORMATION_NOT_FOUND"}, describe(result.issues)


# --------------------------------------------------------------------------------------
# PORT_SCALE_NARROWING
# --------------------------------------------------------------------------------------


def narrowing(result, level: str | None = "warning", **filters):
    """PORT_SCALE_NARROWING issues. §2.1: `warning` only when an intermediate port narrows a
    decimal of larger scale (results can change); `info` when the value comes from a double,
    and for target columns (the target cast rounds, so that narrowing is emulated)."""
    return issues_matching(result.issues, level=level, code="PORT_SCALE_NARROWING", **filters)


def narrowing_levels(result) -> list[str]:
    return [i.level for i in narrowing(result, level=None)]


def price_pipeline(port: P, target_col: Col, source: Table = WIDGETS, field: str = "UNIT_PRICE"):
    """SQ.<field> -> EXP_PRICE.<port> (pass-through) -> target column."""
    exp = transformation("EXP_PRICE", "Expression", [io("WIDGET_ID", "string", 20), port])
    target = Table(
        "TGT_PRICE", (Col("WIDGET_ID", "varchar2", 20), target_col), owner=None, dbd=None
    )
    xml = linear_folder(
        [Step(exp, inputs={port.name: field})],
        source=source,
        target=target,
        target_links={"WIDGET_ID": "WIDGET_ID", target_col.name: port.name},
    )
    return convert_xml(xml)


def test_connector_into_a_port_of_smaller_scale_is_reported():
    # UNIT_PRICE is decimal(12, 2) in the Source Qualifier and lands in a decimal(12, 0) port
    result = price_pipeline(io("PRICE", "decimal", 12, 0), Col("PRICE", "number(p,s)", 12, 2))
    warnings = narrowing(result)
    assert len(warnings) == 1, describe(result.issues)
    assert str(warnings[0].transformation).upper() == "EXP_PRICE"
    assert str(warnings[0].port).upper() == "PRICE"
    assert warnings[0].mapping == "m_SYNTH_WIDGETS"
    assert narrowing_levels(result) == ["warning"]  # and nothing else is reported


def test_intermediate_port_scale_is_not_emulated():
    # §2.1: only the target cast rounds. 2.50 passes through the decimal(12, 0) port unrounded.
    result = price_pipeline(io("PRICE", "decimal", 12, 0), Col("PRICE", "number(p,s)", 12, 2))
    prices = run_model(only_model(result).sql, WIDGET_TABLES).column("price")
    assert prices == [Decimal("2.50"), Decimal("1.00"), None, Decimal("10.00")]


def test_target_column_of_smaller_scale_is_an_info():
    result = price_pipeline(io("PRICE", "decimal", 12, 2), Col("PRICE_WHOLE", "number(p,s)", 12, 0))
    notes = narrowing(result, level="info")
    assert len(notes) == 1, describe(result.issues)
    assert str(notes[0].port).upper() == "PRICE_WHOLE"
    assert narrowing_levels(result) == ["info"]
    # the target cast does round: 2.50 -> 3 (or 2), never 2.50
    assert run_model(only_model(result).sql, WIDGET_TABLES).column("price_whole")[0] in (2, 3)


RATES = Table("SRC_RATES", (Col("WIDGET_ID", "varchar2", 20), Col("RATE", "double", 15)))


def test_double_into_a_decimal_port_is_an_info():
    result = price_pipeline(
        io("RATE", "decimal", 10, 2), Col("RATE", "double", 15), source=RATES, field="RATE"
    )
    notes = narrowing(result, level="info")
    assert [str(n.port).upper() for n in notes] == ["RATE"], describe(result.issues)
    assert str(notes[0].transformation).upper() == "EXP_PRICE"
    assert narrowing_levels(result) == ["info"]


def test_double_into_a_decimal_target_column_is_an_info():
    result = price_pipeline(
        io("RATE", "double", 15), Col("RATE_DEC", "number(p,s)", 10, 2), source=RATES, field="RATE"
    )
    notes = narrowing(result, level="info")
    assert [str(n.port).upper() for n in notes] == ["RATE_DEC"], describe(result.issues)
    assert narrowing_levels(result) == ["info"]


def expression_pipeline(port: P, source_port: P | None = None):
    ports = [
        io("WIDGET_ID", "string", 20),
        source_port or inp("UNIT_PRICE", "decimal", 12, 2),
        port,
    ]
    target = Table(
        "TGT_PRICE",
        (Col("WIDGET_ID", "varchar2", 20), Col("RESULT", "double", 15)),
        owner=None,
        dbd=None,
    )
    links = {"WIDGET_ID": "WIDGET_ID", "RESULT": "RESULT"}
    exp = transformation("EXP_PRICE", "Expression", ports)
    return convert_xml(linear_folder([exp], target=target, target_links=links))


def test_output_port_reading_a_port_of_larger_scale_is_reported():
    result = expression_pipeline(out("RESULT", "UNIT_PRICE * 2", "decimal", 12, 0))
    warnings = narrowing(result, transformation="EXP_PRICE")
    assert [str(w.port).upper() for w in warnings] == ["RESULT"], describe(result.issues)
    assert run_model(only_model(result).sql, WIDGET_TABLES).column("result")[0] == 5


def test_variable_port_reading_a_port_of_larger_scale_is_reported():
    ports = [
        io("WIDGET_ID", "string", 20),
        inp("UNIT_PRICE", "decimal", 12, 2),
        var("v_WHOLE", "UNIT_PRICE / 4", "decimal", 12, 0),
        out("RESULT", "v_WHOLE", "decimal", 12, 0),
    ]
    target = Table("TGT_PRICE", (Col("WIDGET_ID", "varchar2", 20), Col("RESULT", "double", 15)))
    exp = transformation("EXP_PRICE", "Expression", ports)
    result = convert_xml(linear_folder([exp], target=target))
    warnings = narrowing(result, transformation="EXP_PRICE")
    assert "V_WHOLE" in {str(w.port).upper() for w in warnings}, describe(result.issues)
    # 2.50 / 4 = 0.625 survives: the decimal(12, 0) variable does not round in SQL
    assert run_model(only_model(result).sql, WIDGET_TABLES).column("result")[0] == 0.625


def test_decimal_output_port_reading_a_double_port_is_reported():
    exp = transformation(
        "EXP_PRICE",
        "Expression",
        [
            io("WIDGET_ID", "string", 20),
            inp("RATE", "double", 15),
            out("RESULT", "RATE * 2", "decimal", 10, 2),
        ],
    )
    target = Table("TGT_PRICE", (Col("WIDGET_ID", "varchar2", 20), Col("RESULT", "double", 15)))
    result = convert_xml(linear_folder([exp], source=RATES, target=target))
    notes = narrowing(result, level="info", transformation="EXP_PRICE")
    assert [str(n.port).upper() for n in notes] == ["RESULT"], describe(result.issues)
    assert narrowing_levels(result) == ["info"]


@pytest.mark.parametrize(
    ("port", "target_col"),
    [
        (io("PRICE", "decimal", 12, 2), Col("PRICE", "number(p,s)", 12, 2)),  # equal
        (io("PRICE", "decimal", 14, 4), Col("PRICE", "number(p,s)", 14, 4)),  # widening
        (io("PRICE", "decimal", 12, 2), Col("PRICE", "number(p,s)", 18, 6)),  # widening target
        (io("PRICE", "decimal", 12, 2), Col("PRICE", "double", 15)),  # decimal -> double
        (io("PRICE", "double", 15), Col("PRICE", "double", 15)),  # decimal -> double port
    ],
    ids=["equal", "wider-port", "wider-target", "double-target", "double-port"],
)
def test_equal_or_wider_scale_is_not_reported(port, target_col):
    result = price_pipeline(port, target_col)
    assert narrowing(result, level=None) == [], describe(result.issues)
    no_errors(result)


@pytest.mark.parametrize(
    "port",
    [
        out("RESULT", "UNIT_PRICE * 2", "decimal", 12, 2),  # same scale
        out("RESULT", "UNIT_PRICE * 2", "decimal", 18, 4),  # wider
        out("RESULT", "UNIT_PRICE * 2", "double", 15),  # into a double
        out("RESULT", "TO_CHAR(UNIT_PRICE)", "string", 30),  # not a decimal port at all
        # §2.1: only ports whose value can become the result count. Here UNIT_PRICE is only
        # an argument of a function that returns something else.
        out("RESULT", "LENGTH(TO_CHAR(UNIT_PRICE))", "decimal", 12, 0),
        out("RESULT", "IIF(UNIT_PRICE > 1, 1, 0)", "decimal", 1, 0),
    ],
    ids=["equal", "wider", "double", "string", "function-argument", "condition-only"],
)
def test_expression_into_an_equal_or_wider_port_is_not_reported(port):
    result = expression_pipeline(port)
    assert narrowing(result, level=None) == [], describe(result.issues)


@pytest.mark.parametrize(
    "expression",
    ["IIF(UNIT_PRICE > 1, UNIT_PRICE, 0)", "NVL(UNIT_PRICE, 0)", "0 - UNIT_PRICE"],
    ids=["iif-result", "nvl-result", "operand"],
)
def test_port_whose_value_can_become_the_result_counts(expression):
    result = expression_pipeline(out("RESULT", expression, "decimal", 12, 0))
    warnings = narrowing(result, transformation="EXP_PRICE")
    assert [str(w.port).upper() for w in warnings] == ["RESULT"], describe(result.issues)


def test_links_from_source_definitions_are_not_checked():
    # source column number(12, 2) -> Source Qualifier port decimal(12, 0): §2.1 excludes it
    mb = MappingBuilder("m_SYNTH_WIDGETS")
    mb.source_instance("SRC_WIDGETS")
    sq_ports = [io("WIDGET_ID", "string", 20), io("UNIT_PRICE", "decimal", 12, 0)]
    mb.add(transformation(SQ, "Source Qualifier", sq_ports), associated=["SRC_WIDGETS"])
    mb.link("SRC_WIDGETS", SQ, ["WIDGET_ID", "UNIT_PRICE"])
    target = Table(
        "TGT_PRICE",
        (Col("WIDGET_ID", "varchar2", 20), Col("UNIT_PRICE", "number(p,s)", 12, 0)),
        owner=None,
        dbd=None,
    )
    mb.target(target, SQ)
    result = convert_xml(folder_xml([WIDGETS], [target], [mb]))
    assert narrowing(result, level=None) == [], describe(result.issues)


def test_plain_passthrough_mapping_reports_no_narrowing():
    assert "PORT_SCALE_NARROWING" not in codes(convert_xml(linear_folder()).issues)


# --------------------------------------------------------------------------------------
# PORT_DEFAULT_IGNORED
# --------------------------------------------------------------------------------------

DEFAULTS_TARGET = Table(
    "TGT_DEFAULTS",
    (
        Col("WIDGET_ID", "varchar2", 20),
        Col("LABEL", "varchar2", 50),
        Col("QTY_OUT", "number(p,s)", 10, 0),
    ),
    owner=None,
    dbd=None,
)


def defaults_result(label_default: str = "", qty_default: str = "", out_default: str = "NULL"):
    ports = [
        io("WIDGET_ID", "string", 20),
        io("LABEL", "string", 50, default=label_default),
        inp("QTY", "decimal", 10, 0, default=qty_default),
        P("QTY_OUT", "decimal", 10, 0, "OUTPUT", expression="QTY", default=out_default),
    ]
    exp = transformation("EXP_DEFAULTS", "Expression", ports)
    return convert_xml(linear_folder([exp], target=DEFAULTS_TARGET))


def default_ignored(result):
    return issues_matching(
        result.issues, level="warning", code="PORT_DEFAULT_IGNORED", transformation="EXP_DEFAULTS"
    )


def test_default_on_input_and_input_output_ports_is_reported():
    result = defaults_result(label_default="'n/a'", qty_default="0")
    warned = sorted(str(w.port).upper() for w in default_ignored(result))
    assert warned == ["LABEL", "QTY"], describe(result.issues)
    no_errors(result)


def test_ignored_default_means_nulls_stay_null():
    result = defaults_result(label_default="'n/a'", qty_default="0")
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    assert query.column("label") == ["bolt", "nut", None, "gear"]  # W3: not 'n/a'
    assert query.column("qty_out") == [5, None, 2, 0]  # W2: not 0


def test_error_default_on_an_input_port_is_reported_too():
    # PowerCenter would reject the row; the converter keeps it, so it must say so
    result = defaults_result(qty_default="ERROR('quantity is required')")
    assert [str(w.port).upper() for w in default_ignored(result)] == ["QTY"]


@pytest.mark.parametrize("out_default", ["ERROR('transformation error')", "NULL", "", "0"])
def test_output_port_defaults_are_error_handlers_and_not_reported(out_default):
    result = defaults_result(out_default=out_default)
    assert "PORT_DEFAULT_IGNORED" not in codes(result.issues), describe(result.issues)


def test_empty_defaults_are_not_reported():
    assert default_ignored(defaults_result()) == []


def test_null_default_is_a_no_op_and_not_reported():
    # §2.1: replacing NULL by NULL changes nothing
    result = defaults_result(label_default="NULL", qty_default="NULL")
    assert default_ignored(result) == [], describe(result.issues)


# --------------------------------------------------------------------------------------
# OUTER_JOIN_DIRECTION and JOINER_CASE_INSENSITIVE
# --------------------------------------------------------------------------------------

CONDITION = "BIN_CODE1 = BIN_CODE"
PARTS_SQ, BINS_SQ = "SQ_SRC_PARTS", "SQ_SRC_BINS"


def direction(result):
    return issues_matching(
        result.issues, level="info", code="OUTER_JOIN_DIRECTION", transformation="JNR_PARTS_BINS"
    )


@pytest.mark.parametrize(
    ("master_side", "join_type", "kept", "dropped"),
    [
        # Master Outer keeps every DETAIL row, Detail Outer every MASTER row
        ("bins", "Master Outer Join", PARTS_SQ, BINS_SQ),
        ("bins", "Detail Outer Join", BINS_SQ, PARTS_SQ),
        ("parts", "Master Outer Join", BINS_SQ, PARTS_SQ),
        ("parts", "Detail Outer Join", PARTS_SQ, BINS_SQ),
    ],
)
def test_outer_join_names_the_kept_and_the_dropped_instance(master_side, join_type, kept, dropped):
    result = convert_xml(join_xml(join_type, CONDITION, master_side))
    notes = direction(result)
    assert len(notes) == 1, describe(result.issues)
    message = notes[0].message.upper()
    assert kept in message and dropped in message, message
    # SPEC? §2.1 fixes what the message names, not its wording. Taken literally ("naming the
    # instance whose rows are all kept and the one whose unmatched rows are dropped"), the kept
    # instance comes first.
    assert message.index(kept) < message.index(dropped), message


def test_outer_join_message_agrees_with_the_rows():
    # the instance reported as kept really has all its rows in the output
    result = convert_xml(join_xml("Master Outer Join", CONDITION, "bins"))
    rows = run_model(only_model(result).sql, JOIN_TABLES).rows
    assert sorted(r[0] for r in rows) == ["P1", "P2", "P3", "P4", "P5"]  # every part
    assert "B3" not in [r[4] for r in rows]  # the unmatched bin is dropped


def test_normal_join_reports_no_direction():
    result = convert_xml(join_xml("Normal Join", CONDITION))
    assert "OUTER_JOIN_DIRECTION" not in codes(result.issues), describe(result.issues)


def test_case_insensitive_joiner_is_reported():
    result = convert_xml(join_xml("Normal Join", CONDITION, case_sensitive="NO"))
    notes = issues_matching(
        result.issues, level="info", code="JOINER_CASE_INSENSITIVE", transformation="JNR_PARTS_BINS"
    )
    assert len(notes) == 1, describe(result.issues)
    no_errors(result)


def test_case_sensitive_joiner_is_not_reported():
    result = convert_xml(join_xml("Normal Join", CONDITION, case_sensitive="YES"))
    assert "JOINER_CASE_INSENSITIVE" not in codes(result.issues)


# --------------------------------------------------------------------------------------
# SUBSTR start position and CONCAT
# --------------------------------------------------------------------------------------


def rendered(text: str, env: dict[str, str] | None = None) -> tuple[str, list]:
    issues: list = []
    return render(parse(text), env or {}, DuckDBDialect(), issues), issues


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SUBSTR('abcdef', 0, 3)", "abc"),  # PowerCenter treats start 0 as 1
        ("SUBSTR('abcdef', 0)", "abcdef"),
        ("SUBSTR('abcdef', 1, 3)", "abc"),
        ("SUBSTR('abcdef', 2, 3)", "bcd"),
        ("SUBSTR(S, 0, 2)", "xy"),
    ],
)
def test_substr_with_a_literal_start(text, expected):
    sql, issues = rendered(text, {"S": "'xyz'"})
    assert eval_sql(sql) == expected
    assert "SUBSTR_START_ZERO" not in codes(issues)  # nothing uncertain about a literal


@pytest.mark.parametrize(
    "text", ["SUBSTR(S, N, 2)", "SUBSTR(S, N + 1)", "SUBSTR(S, LENGTH(S) - 1)"]
)
def test_substr_with_a_non_literal_start_is_reported(text):
    sql, issues = rendered(text, {"S": "'xyz'", "N": "2"})
    notes = issues_matching(issues, level="info", code="SUBSTR_START_ZERO")
    assert len(notes) == 1, describe(issues)
    assert eval_sql(sql) is not None


def test_substr_with_a_non_literal_start_still_takes_the_right_slice():
    sql, _ = rendered("SUBSTR(S, N, 2)", {"S": "'xyz'", "N": "2"})
    assert eval_sql(sql) == "yz"


def test_concat_function_is_emitted_as_concat_with_an_info():
    sql, issues = rendered("CONCAT(A, B)", {"A": "'ab'", "B": "'cd'"})
    assert "concat(" in sql.lower()
    assert eval_sql(sql) == "abcd"
    assert issues_matching(issues, level="info", code="CONCAT_NULL"), describe(issues)
    assert not issues_matching(issues, level="error")


def test_concat_function_keeps_the_other_side_when_one_is_null():
    # PowerCenter CONCAT returns NULL only if both are NULL; DuckDB's concat() skips NULLs
    sql, _ = rendered("CONCAT(A, B)", {"A": "cast(null as varchar)", "B": "'cd'"})
    assert eval_sql(sql) == "cd"


# --------------------------------------------------------------------------------------
# reserved words as port and column names
# --------------------------------------------------------------------------------------

TEXT_WORDS = ["LEFT", "RIGHT", "FULL", "JOIN", "IS", "LIKE", "SELECT", "TABLE", "USER"]
NUMBER_WORDS = ["ORDER", "GROUP"]
WORDS = Table(
    "SRC_WORDS",
    tuple(Col(w, "varchar2", 10) for w in TEXT_WORDS)
    + tuple(Col(w, "number(p,s)", 10, 0) for w in NUMBER_WORDS),
)
WORD_ROWS = [
    ("l1", "r1", "f1", "j1", "y", "k1", "s1", "t1", "u1", 3, 10),
    ("l2", "r2", "f2", "j2", "n", "k2", "s2", "t2", "u2", 5, 20),
    ("l3", None, "f3", "j3", "y", "k3", "s3", "t3", "u3", None, 30),
]
WORD_DDL = ", ".join(
    [f'"{w.lower()}" varchar' for w in TEXT_WORDS]
    + [f'"{w.lower()}" integer' for w in NUMBER_WORDS]
)
WORD_TABLES = {"landing.src_words": (WORD_DDL, WORD_ROWS)}
WORD_PORTS = [passthru(w, "string", 10) for w in TEXT_WORDS] + [
    passthru(w, "decimal", 10, 0) for w in NUMBER_WORDS
]


def test_reserved_words_through_expression_filter_and_sorter():
    exp = transformation(
        "EXP_WORDS",
        "Expression",
        [
            *WORD_PORTS,
            var("v_SUM", "ORDER + GROUP", "decimal", 10, 0),
            out("INNER", "LEFT || '-' || RIGHT", "string", 30),
            out("OUTER", "v_SUM", "decimal", 10, 0),
        ],
    )
    names = [*TEXT_WORDS, *NUMBER_WORDS, "INNER", "OUTER"]
    passed = [
        io(n, "decimal" if n in (*NUMBER_WORDS, "OUTER") else "string", 30, sort_key=(n == "ORDER"))
        for n in names
    ]
    fil = transformation(
        "FIL_WORDS",
        "Filter",
        [io(p.name, p.datatype, 30) for p in passed],
        {"Filter Condition": "IS = 'y' AND LIKE != 'zz' AND NOT ISNULL(USER)"},
    )
    srt = transformation("SRT_WORDS", "Sorter", passed, {"Distinct": "NO", "Case Sensitive": "YES"})
    target = Table(
        "TGT_WORDS",
        tuple(
            Col(n, "number(p,s)" if n in (*NUMBER_WORDS, "OUTER") else "varchar2", 30)
            for n in names
        ),
        owner=None,
        dbd=None,
    )
    result = convert_xml(linear_folder([exp, fil, srt], source=WORDS, target=target))
    query = run_model(only_model(result).sql, WORD_TABLES)
    assert query.columns == [n.lower() for n in names]
    assert query.rows == sorted_rows(
        [
            ("l1", "r1", "f1", "j1", "y", "k1", "s1", "t1", "u1", 3, 10, "l1-r1", 13),
            # NULL in || and in + gives NULL in SQL
            ("l3", None, "f3", "j3", "y", "k3", "s3", "t3", "u3", None, 30, None, None),
        ]
    )
    no_errors(result)


def test_reserved_words_through_an_aggregator():
    aggregator = transformation(
        "AGG_WORDS",
        "Aggregator",
        [
            group_by("IS", "string", 10),
            agg("FULL", "SUM(ORDER)", "decimal", 10, 0),
            agg("JOIN", "COUNT(*)", "decimal", 10, 0),
            agg("TABLE", "MAX(GROUP)", "decimal", 10, 0),
            inp("ORDER", "decimal", 10, 0),
            inp("GROUP", "decimal", 10, 0),
        ],
    )
    target = Table(
        "TGT_WORD_TOTALS",
        (
            Col("IS", "varchar2", 10),
            Col("FULL", "number(p,s)", 10, 0),
            Col("JOIN", "number(p,s)", 10, 0),
            Col("TABLE", "number(p,s)", 10, 0),
        ),
        owner=None,
        dbd=None,
    )
    result = convert_xml(linear_folder([aggregator], source=WORDS, target=target))
    query = run_model(only_model(result).sql, WORD_TABLES)
    assert query.columns == ["is", "full", "join", "table"]
    assert query.rows == sorted_rows([("y", 3, 2, 30), ("n", 5, 1, 20)])
    no_errors(result)


def test_reserved_words_through_a_joiner():
    # the same source twice; ports called LEFT / USER on the detail side, LIKE / TABLE on the
    # master side, so the join condition itself is made of reserved words
    joiner = transformation(
        "JNR_WORDS",
        "Joiner",
        [
            io("USER", "string", 10),
            io("LEFT", "string", 10),
            master("LIKE", "string", 10),
            master("TABLE", "string", 10),
        ],
        {"Join Condition": "LIKE = LEFT", "Join Type": "Master Outer Join"},
    )
    target = Table(
        "TGT_WORD_PAIRS",
        tuple(Col(n, "varchar2", 10) for n in ("USER", "LEFT", "LIKE", "TABLE")),
        owner=None,
        dbd=None,
    )
    mb = MappingBuilder("m_SYNTH_WORDS")
    mb.source(WORDS)
    mb.source(WORDS, instance="SRC_WORDS1", sq_name="SQ_SRC_WORDS1")
    mb.add(joiner)
    mb.link("SQ_SRC_WORDS", "JNR_WORDS", ["USER", "LEFT"])
    mb.link("SQ_SRC_WORDS1", "JNR_WORDS", {"RIGHT": "LIKE", "TABLE": "TABLE"})
    mb.target(target, "JNR_WORDS")
    result = convert_xml(folder_xml([WORDS], [target], [mb]))
    query = run_model(only_model(result).sql, WORD_TABLES)
    assert query.columns == ["user", "left", "like", "table"]
    # detail.left never equals master.right ('l1' vs 'r1'): every detail row is kept, unmatched
    assert query.rows == sorted_rows(
        [("u1", "l1", None, None), ("u2", "l2", None, None), ("u3", "l3", None, None)]
    )
    no_errors(result)
