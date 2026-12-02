"""Stage 1 transformations through convert(): Source Qualifier, target, Expression, Filter,
Sorter and unsupported types (SPEC §3.1–§3.3, §3.5 first two bullets).

Every test builds a small synthetic mapping, converts it and runs the model in DuckDB.
Source rows (see helpers.WIDGET_ROWS):

    W1  bolt  qty 5     2.50   2024-03-05 14:30
    W2  nut   qty NULL  1.00   2024-03-06
    W3  NULL  qty 2     NULL   NULL
    W4  gear  qty 0     10.00  2023-12-31 23:59:59
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

import pytest

from helpers import (
    WIDGET_COPY,
    WIDGET_PORTS,
    WIDGET_ROWS,
    WIDGET_TABLES,
    WIDGETS,
    WIDGETS_DDL,
    Col,
    MappingBuilder,
    Step,
    Table,
    describe,
    folder_xml,
    inp,
    io,
    issues_matching,
    linear_folder,
    out,
    run_model,
    sorted_rows,
    source_qualifier,
    transformation,
    var,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

MAPPING = "m_SYNTH_WIDGETS"
SQ = "SQ_SRC_WIDGETS"


def convert_xml(xml: str):
    return convert(parse_string(xml))


def only_model(result):
    assert len(result.models) == 1, [m.name for m in result.models]
    return result.models[0]


def no_errors(result) -> None:
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def cte_names(sql: str) -> list[str]:
    """Names of the CTEs of a generated model, in order of appearance."""
    return re.findall(r"(?:\bwith|,)\s*(\w+)\s+as\s*\(", sql, flags=re.IGNORECASE)


# --------------------------------------------------------------------------------------
# Source Qualifier -> target
# --------------------------------------------------------------------------------------

FACTS = Table(
    "TGT_WIDGET_FACTS",
    (
        Col("ITEM_KEY", "varchar2", 20, nullable=False),
        Col("ITEM_LABEL", "varchar2", 50),
        Col("UNITS", "number(p,s)", 10, 0),
        Col("PRICE_EACH", "number(p,s)", 12, 2),
        Col("BUILT_AT", "date", 19),
    ),
    owner=None,
    dbd=None,
)
FACT_LINKS = {
    "ITEM_KEY": "WIDGET_ID",
    "ITEM_LABEL": "LABEL",
    "UNITS": "QTY",
    "PRICE_EACH": "UNIT_PRICE",
    "BUILT_AT": "MADE_ON",
}


@pytest.fixture(scope="module")
def passthrough():
    return convert_xml(linear_folder(target=FACTS, target_links=FACT_LINKS))


def test_passthrough_rows_and_renamed_columns(passthrough):
    model = only_model(passthrough)
    result = run_model(model.sql, WIDGET_TABLES)
    # target column names, lower-case, in target column order
    assert result.columns == ["item_key", "item_label", "units", "price_each", "built_at"]
    assert result.rows == sorted_rows(WIDGET_ROWS)
    no_errors(passthrough)


def test_model_is_named_after_the_target_table(passthrough):
    model = only_model(passthrough)
    assert model.name == "tgt_widget_facts"
    assert model.mapping == MAPPING


def test_model_shape(passthrough):
    sql = only_model(passthrough).sql
    assert re.match(r"\s*\{\{\s*config\(\s*materialized\s*=\s*['\"]table['\"]\s*\)\s*\}\}", sql)
    assert re.search(r"select\s+\*\s+from\s+final\s*$", sql.strip())
    # one CTE per upstream instance, lower-cased instance name, then `final`
    assert cte_names(sql) == ["sq_src_widgets", "final"]


def test_model_uses_source_macro_with_lower_cased_owner_and_table(passthrough):
    model = only_model(passthrough)
    assert re.search(r"\{\{\s*source\(\s*'landing'\s*,\s*'src_widgets'\s*\)\s*\}\}", model.sql)
    assert "ref(" not in model.sql
    assert not model.refs
    assert len(model.sources) == 1
    assert len(passthrough.sources) == 1


def test_generated_sql_is_lower_case(passthrough):
    sql = only_model(passthrough).sql
    for name in ["WIDGET_ID", "ITEM_KEY", "SQ_SRC_WIDGETS", "SRC_WIDGETS", "LANDING", "UNIT_PRICE"]:
        assert name not in sql
        assert name.lower() in sql


def test_model_columns_follow_the_target(passthrough):
    assert len(only_model(passthrough).columns) == 5


def test_passthrough_raises_no_warnings_or_errors(passthrough):
    assert not issues_matching(passthrough.issues, level="warning"), describe(passthrough.issues)
    no_errors(passthrough)


def test_target_column_order_wins_over_connector_order():
    links = dict(reversed(list(FACT_LINKS.items())))  # connectors in the opposite order
    model = only_model(convert_xml(linear_folder(target=FACTS, target_links=links)))
    result = run_model(model.sql, WIDGET_TABLES)
    assert result.columns == ["item_key", "item_label", "units", "price_each", "built_at"]
    assert result.rows == sorted_rows(WIDGET_ROWS)


def test_only_connected_source_columns_are_needed_downstream():
    target = Table("TGT_NARROW", (Col("ITEM_KEY", "varchar2", 20), Col("UNITS", "number", 10, 0)))
    xml = linear_folder(target=target, target_links={"UNITS": "QTY", "ITEM_KEY": "WIDGET_ID"})
    result = run_model(only_model(convert_xml(xml)).sql, WIDGET_TABLES)
    assert result.rows == [("W1", 5), ("W2", None), ("W3", 2), ("W4", 0)]


def test_instance_names_that_differ_from_table_names_resolve_through_transformation_name():
    xml = linear_folder(
        target=FACTS,
        target_links=FACT_LINKS,
        source_instance="SRC_WIDGETS7",
        target_instance="TGT_WIDGET_FACTS3",
    )
    result = convert_xml(xml)
    model = only_model(result)
    # the model is named after the target *table*, the source() after the source *table*
    assert model.name == "tgt_widget_facts"
    assert re.search(r"source\(\s*'landing'\s*,\s*'src_widgets'\s*\)", model.sql)
    assert "src_widgets7" not in model.sql
    assert run_model(model.sql, WIDGET_TABLES).rows == sorted_rows(WIDGET_ROWS)
    no_errors(result)


# --- source() vs ref() ----------------------------------------------------------------

GADGET_COLS = (Col("GADGET_ID", "varchar2", 20), Col("WEIGHT", "number(p,s)", 8, 2))
GADGET_ROWS = [("G1", Decimal("1.50")), ("G2", None)]
GADGET_OUT = Table("TGT_GADGET_OUT", GADGET_COLS, owner=None, dbd=None)


def test_source_named_like_a_target_in_the_export_becomes_a_ref():
    # STG_GADGETS is both a SOURCE (owner STAGE) and a TARGET definition of this export:
    # it is produced by another model, so it must be read with ref(), not source().
    as_source = Table("STG_GADGETS", GADGET_COLS, owner="STAGE", dbd="DBD_Stage")
    as_target = Table("STG_GADGETS", GADGET_COLS, owner=None, dbd=None)
    xml = linear_folder(source=as_source, target=GADGET_OUT, extra_targets=[as_target])
    result = convert_xml(xml)
    model = only_model(result)
    assert re.search(r"\{\{\s*ref\(\s*'stg_gadgets'\s*\)\s*\}\}", model.sql)
    assert "source(" not in model.sql
    assert "stg_gadgets" in [str(r).lower() for r in model.refs]
    assert not model.sources
    assert len(result.sources) == 0
    # only main.stg_gadgets exists: a source('stage', ...) would not resolve
    tables = {"stg_gadgets": ("gadget_id varchar, weight decimal(8,2)", GADGET_ROWS)}
    assert run_model(model.sql, tables).rows == sorted_rows(GADGET_ROWS)
    no_errors(result)


def test_ref_rule_also_applies_when_the_source_instance_is_renamed():
    as_source = Table("STG_GADGETS", GADGET_COLS, owner="STAGE", dbd="DBD_Stage")
    as_target = Table("STG_GADGETS", GADGET_COLS, owner=None, dbd=None)
    xml = linear_folder(
        source=as_source,
        target=GADGET_OUT,
        extra_targets=[as_target],
        source_instance="STG_GADGETS2",
    )
    model = only_model(convert_xml(xml))
    assert re.search(r"ref\(\s*'stg_gadgets'\s*\)", model.sql)
    assert "stg_gadgets2" not in model.sql


def test_source_named_like_no_target_stays_a_source():
    as_source = Table("STG_GADGETS", GADGET_COLS, owner="STAGE", dbd="DBD_Stage")
    model = only_model(convert_xml(linear_folder(source=as_source, target=GADGET_OUT)))
    assert re.search(r"source\(\s*'stage'\s*,\s*'stg_gadgets'\s*\)", model.sql)
    assert "ref(" not in model.sql
    tables = {"stage.stg_gadgets": ("gadget_id varchar, weight decimal(8,2)", GADGET_ROWS)}
    assert run_model(model.sql, tables).rows == sorted_rows(GADGET_ROWS)


@pytest.mark.parametrize(
    ("owner", "dbd", "schema"),
    [
        ("Landing_Zone", "DBD_Stuff", "landing_zone"),  # owner, lower-cased
        ("", "DBD_Stuff", "dbd_stuff"),  # empty owner -> DBD name
        (None, "DBD_Stuff", "dbd_stuff"),  # no OWNERNAME attribute -> DBD name
        ("", "", "raw"),  # neither -> raw
        (None, None, "raw"),
    ],
)
def test_source_schema_falls_back_from_owner_to_dbd_to_raw(owner, dbd, schema):
    source = Table("SRC_GADGETS", GADGET_COLS, owner=owner, dbd=dbd)
    model = only_model(convert_xml(linear_folder(source=source, target=GADGET_OUT)))
    assert re.search(rf"source\(\s*'{schema}'\s*,\s*'src_gadgets'\s*\)", model.sql), model.sql
    tables = {f"{schema}.src_gadgets": ("gadget_id varchar, weight decimal(8,2)", GADGET_ROWS)}
    assert run_model(model.sql, tables).rows == sorted_rows(GADGET_ROWS)


# --- Source Qualifier attributes --------------------------------------------------------

DUPLICATE_ROWS = [
    ("W1", "bolt", 5, Decimal("2.50"), None),
    ("W1", "bolt", 5, Decimal("2.50"), None),
    ("W2", None, None, None, None),
    ("W2", None, None, None, None),
    ("W3", "nut", 1, Decimal("1.00"), None),
]
DUPLICATE_TABLES = {"landing.src_widgets": (WIDGETS_DDL, DUPLICATE_ROWS)}


def test_select_distinct_removes_duplicate_rows():
    result = convert_xml(linear_folder(sq_attributes={"Select Distinct": "YES"}))
    rows = run_model(only_model(result).sql, DUPLICATE_TABLES).rows
    assert rows == sorted_rows(set(DUPLICATE_ROWS))  # NULL-only duplicates collapse too
    no_errors(result)


def test_without_select_distinct_duplicates_are_kept():
    result = convert_xml(linear_folder(sq_attributes={"Select Distinct": "NO"}))
    assert run_model(only_model(result).sql, DUPLICATE_TABLES).rows == sorted_rows(DUPLICATE_ROWS)
    assert "distinct" not in only_model(result).sql.lower()


def test_source_filter_is_appended_as_where_with_a_warning():
    result = convert_xml(linear_folder(sq_attributes={"Source Filter": "QTY > 1"}))
    model = only_model(result)
    assert run_model(model.sql, WIDGET_TABLES).column("widget_id") == ["W1", "W3"]
    assert "QTY > 1" in model.sql  # raw source SQL, copied as is
    warnings = issues_matching(
        result.issues, level="warning", code="SQ_SOURCE_FILTER", transformation=SQ
    )
    assert warnings, describe(result.issues)
    assert all(w.mapping == MAPPING for w in warnings)
    no_errors(result)


def test_source_filter_text_is_not_parsed_as_a_powercenter_expression():
    # `IN (...)` and `LIKE` are SQL, not PowerCenter expression syntax
    source_filter = "LABEL LIKE 'b%' OR QTY IN (0, 2)"
    result = convert_xml(linear_folder(sq_attributes={"Source Filter": source_filter}))
    model = only_model(result)
    assert run_model(model.sql, WIDGET_TABLES).column("widget_id") == ["W1", "W3", "W4"]
    no_errors(result)


@pytest.mark.parametrize(
    ("attributes", "code"),
    [
        (
            {"Sql Query": "SELECT WIDGET_ID, LABEL, QTY, UNIT_PRICE, MADE_ON FROM SRC_WIDGETS"},
            "SQ_SQL_OVERRIDE",
        ),
        ({"User Defined Join": "SRC_WIDGETS.WIDGET_ID = SRC_OTHER.WIDGET_ID"}, "SQ_USER_JOIN"),
    ],
)
def test_sql_override_and_user_defined_join_are_errors(attributes, code):
    result = convert_xml(linear_folder(sq_attributes=attributes))  # must not raise
    errors = issues_matching(result.issues, level="error", code=code, transformation=SQ)
    assert errors, describe(result.issues)
    assert all(e.mapping == MAPPING for e in errors)
    # §2.1: an error never stops convert(); the model is still emitted
    assert [m.name for m in result.models] == ["tgt_widget_copy"]


def test_empty_override_attributes_are_not_errors():
    attributes = {"Sql Query": "", "User Defined Join": "", "Source Filter": ""}
    result = convert_xml(linear_folder(sq_attributes=attributes))
    assert result.issues == [] or not issues_matching(result.issues, transformation=SQ), describe(
        result.issues
    )


def test_source_qualifier_with_two_associated_sources_is_an_error():
    other = Table("SRC_OTHER", (Col("WIDGET_ID", "varchar2", 20),))
    xml = linear_folder(sq_extra_associated=["SRC_OTHER"], extra_sources=[other])
    result = convert_xml(xml)  # must not raise
    assert issues_matching(
        result.issues, level="error", code="SQ_MULTIPLE_SOURCES", transformation=SQ
    ), describe(result.issues)


# --------------------------------------------------------------------------------------
# Target: casts and unconnected columns
# --------------------------------------------------------------------------------------

# target column -> (PowerCenter datatype, precision, scale, upstream field, DuckDB type)
CASTS = {
    "C_VARCHAR2": ("varchar2", 50, 0, "LABEL", "VARCHAR"),
    "C_VARCHAR": ("varchar", 50, 0, "LABEL", "VARCHAR"),
    "C_CHAR": ("char", 5, 0, "LABEL", "VARCHAR"),
    "C_NVARCHAR2": ("nvarchar2", 50, 0, "LABEL", "VARCHAR"),
    "C_STRING": ("string", 50, 0, "LABEL", "VARCHAR"),
    "C_NSTRING": ("nstring", 50, 0, "LABEL", "VARCHAR"),
    "C_TEXT": ("text", 4000, 0, "LABEL", "VARCHAR"),
    "C_NUMBER_PS": ("number(p,s)", 12, 2, "UNIT_PRICE", "DECIMAL(12,2)"),
    "C_NUMBER_PS_0": ("number(p,s)", 9, 0, "QTY", "DECIMAL(9,0)"),
    "C_DECIMAL": ("decimal", 8, 3, "UNIT_PRICE", "DECIMAL(8,3)"),
    "C_NUMBER_P": ("number", 10, 0, "QTY", "DOUBLE"),  # plain `number` is always double
    "C_NUMBER": ("number", 0, 0, "UNIT_PRICE", "DOUBLE"),  # precision 0
    "C_INTEGER": ("integer", 10, 0, "QTY", "INTEGER"),
    "C_SMALLINT": ("small integer", 5, 0, "QTY", "INTEGER"),
    "C_BIGINT": ("bigint", 19, 0, "QTY", "BIGINT"),
    "C_DOUBLE": ("double", 15, 0, "UNIT_PRICE", "DOUBLE"),
    "C_FLOAT": ("float", 15, 0, "UNIT_PRICE", "DOUBLE"),
    "C_REAL": ("real", 7, 0, "UNIT_PRICE", "DOUBLE"),
    "C_DATE": ("date", 19, 0, "MADE_ON", "TIMESTAMP"),  # an Oracle DATE has a time part
    "C_TIMESTAMP": ("timestamp", 26, 6, "MADE_ON", "TIMESTAMP"),
    "C_DATETIME": ("date/time", 29, 9, "MADE_ON", "TIMESTAMP"),
}


@pytest.fixture(scope="module")
def casts():
    cols = [Col("WIDGET_ID", "varchar2", 20)]
    cols += [Col(name, dt, p, s) for name, (dt, p, s, _, _) in CASTS.items()]
    links = {"WIDGET_ID": "WIDGET_ID", **{name: spec[3] for name, spec in CASTS.items()}}
    result = convert_xml(linear_folder(target=Table("TGT_CASTS", tuple(cols)), target_links=links))
    return result, run_model(only_model(result).sql, WIDGET_TABLES)


def test_target_datatype_mapping(casts):
    _, query = casts
    actual = {name: query.type_of(name.lower()) for name in CASTS}
    assert actual == {name: spec[4] for name, spec in CASTS.items()}


def test_known_datatypes_raise_no_issue(casts):
    result, _ = casts
    assert not issues_matching(result.issues, level="warning"), describe(result.issues)
    no_errors(result)


def test_target_casts_keep_the_values(casts):
    _, query = casts
    assert query.column("c_number_ps") == [Decimal("2.50"), Decimal("1.00"), None, Decimal("10.00")]
    assert query.column("c_integer") == [5, None, 2, 0]
    assert query.column("c_double") == [2.5, 1.0, None, 10.0]
    assert query.column("c_date")[0] == datetime(2024, 3, 5, 14, 30)  # time part survives
    assert query.column("c_char") == ["bolt", "nut", None, "gear"]


def test_plain_number_keeps_fractions_from_source_to_target():
    # §3.2: PowerCenter exports an Oracle NUMBER without precision as `number` 15/0.
    # decimal(15, 0) would round 2.75 to 3; the mapping must be double.
    source = Table(
        "SRC_READINGS", (Col("READING_ID", "varchar2", 20), Col("LEVEL_VALUE", "number", 15, 0))
    )
    target = Table(
        "TGT_READINGS",
        (Col("READING_ID", "varchar2", 20), Col("LEVEL_VALUE", "number", 15, 0)),
        owner=None,
        dbd=None,
    )
    result = convert_xml(linear_folder(source=source, target=target))
    rows = [("R1", 2.75), ("R2", 0.001), ("R3", None), ("R4", 4.0)]
    tables = {"landing.src_readings": ("reading_id varchar, level_value double", rows)}
    query = run_model(only_model(result).sql, tables)
    assert query.type_of("level_value") == "DOUBLE"
    assert query.rows == rows
    no_errors(result)


def test_unknown_target_datatype_becomes_varchar_with_a_warning():
    target = Table(
        "TGT_ODD", (Col("WIDGET_ID", "varchar2", 20), Col("ODD_COL", "sdo_geometry", 10))
    )
    xml = linear_folder(target=target, target_links={"WIDGET_ID": "WIDGET_ID", "ODD_COL": "LABEL"})
    result = convert_xml(xml)
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    assert query.type_of("odd_col") == "VARCHAR"
    assert query.column("odd_col") == ["bolt", "nut", None, "gear"]
    warnings = issues_matching(result.issues, level="warning", code="UNKNOWN_DATATYPE")
    assert any(str(w.port).upper() == "ODD_COL" for w in warnings), describe(result.issues)
    no_errors(result)


def test_unconnected_target_column_is_a_typed_null_with_a_warning():
    links = {**FACT_LINKS, "PRICE_EACH": None, "BUILT_AT": None}
    result = convert_xml(linear_folder(target=FACTS, target_links=links))
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    # the column is still there, in its place, with the target type
    assert query.columns == ["item_key", "item_label", "units", "price_each", "built_at"]
    assert query.column("price_each") == [None] * 4
    assert query.column("built_at") == [None] * 4
    assert query.type_of("price_each") == "DECIMAL(12,2)"
    assert query.type_of("built_at") == "TIMESTAMP"
    assert query.column("units") == [5, None, 2, 0]
    warnings = issues_matching(result.issues, level="warning", code="UNCONNECTED_TARGET_COLUMN")
    warned_ports = {str(w.port).upper() for w in warnings}
    assert {"PRICE_EACH", "BUILT_AT"} <= warned_ports, describe(result.issues)
    assert "UNITS" not in warned_ports
    assert all(w.mapping == MAPPING for w in warnings)
    no_errors(result)


# --------------------------------------------------------------------------------------
# Expression
# --------------------------------------------------------------------------------------

CALC_PORTS = [
    io("WIDGET_ID", "string", 20),
    io("LABEL", "string", 50),
    inp("IN_QTY", "decimal", 10, 0),
    inp("UNIT_PRICE", "decimal", 12, 2),
    var("v_GROSS", "IN_QTY * UNIT_PRICE", "decimal", 14, 2),
    var("v_DOUBLE", "v_GROSS * 2", "decimal", 14, 2),  # a variable using a variable above it
    out("GROSS", "v_GROSS", "decimal", 14, 2),
    out("DOUBLE_PLUS", "v_DOUBLE + 1", "decimal", 14, 2),
    out("SIZE_BAND", "IIF(IN_QTY >= 5, 'big', 'small')", "string", 5),
    out("SHOUT", "UPPER(LABEL)", "string", 50),
]
CALC = transformation("EXP_CALC", "Expression", CALC_PORTS)
CALC_TARGET = Table(
    "TGT_CALC",
    (
        Col("WIDGET_ID", "varchar2", 20),
        Col("LABEL", "varchar2", 50),
        Col("GROSS", "number(p,s)", 14, 2),
        Col("DOUBLE_PLUS", "number(p,s)", 14, 2),
        Col("SIZE_BAND", "varchar2", 5),
        Col("SHOUT", "varchar2", 50),
    ),
    owner=None,
    dbd=None,
)
CALC_EXPECTED = [
    # gross = qty * price; double_plus = gross * 2 + 1; band: NULL qty -> else branch
    ("W1", "bolt", Decimal("12.50"), Decimal("26.00"), "big", "BOLT"),
    ("W2", "nut", None, None, "small", "NUT"),
    ("W3", None, None, None, "small", None),
    ("W4", "gear", Decimal("0.00"), Decimal("1.00"), "small", "GEAR"),
]


@pytest.fixture(scope="module")
def calc():
    step = Step(CALC, inputs={"IN_QTY": "QTY"})  # the input port is renamed by the connector
    return convert_xml(linear_folder([step], target=CALC_TARGET))


def test_expression_passthrough_output_and_chained_variable_ports(calc):
    assert run_model(only_model(calc).sql, WIDGET_TABLES).rows == CALC_EXPECTED
    no_errors(calc)
    assert not issues_matching(calc.issues, level="warning"), describe(calc.issues)


def test_expression_becomes_one_cte_named_after_the_instance(calc):
    assert cte_names(only_model(calc).sql) == ["sq_src_widgets", "exp_calc", "final"]


def test_expression_cte_exposes_exactly_its_output_ports(calc):
    # input-only ports (in_qty, unit_price) and variable ports are not columns of the CTE
    query = run_model(only_model(calc).sql, WIDGET_TABLES, cte="exp_calc")
    assert sorted(query.columns) == sorted(
        ["widget_id", "label", "gross", "double_plus", "size_band", "shout"]
    )


def test_expression_cte_values_before_the_target_cast(calc):
    query = run_model(
        only_model(calc).sql,
        WIDGET_TABLES,
        cte="exp_calc",
        select="widget_id, gross, double_plus, size_band",
    )
    assert query.rows == [
        ("W1", 12.5, 26, "big"),
        ("W2", None, None, "small"),
        ("W3", None, None, "small"),
        ("W4", 0, 1, "small"),
    ]


def test_expression_port_references_are_case_insensitive():
    ports = [
        io("WIDGET_ID", "string", 20),
        inp("QTY", "decimal", 10, 0),
        inp("UNIT_PRICE", "decimal", 12, 2),
        var("v_Gross", "qty * Unit_Price", "decimal", 14, 2),
        out("GROSS", "V_GROSS + 0", "decimal", 14, 2),
    ]
    target = Table(
        "TGT_GROSS", (Col("WIDGET_ID", "varchar2", 20), Col("GROSS", "number(p,s)", 14, 2))
    )
    result = convert_xml(
        linear_folder([transformation("EXP_CASE", "Expression", ports)], target=target)
    )
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == [
        ("W1", 12.5),
        ("W2", None),
        ("W3", None),
        ("W4", 0),
    ]
    no_errors(result)


def test_variable_used_twice_and_through_two_levels():
    # v_A, v_B (uses v_A), v_C (uses v_A and v_B): all defined above their use -> inlined
    ports = [
        io("WIDGET_ID", "string", 20),
        inp("QTY", "decimal", 10, 0),
        var("v_A", "QTY + 1"),
        var("v_B", "v_A * 2"),
        var("v_C", "v_B - v_A"),
        out("A_OUT", "v_A", "decimal", 18, 0),
        out("B_OUT", "v_B", "decimal", 18, 0),
        out("C_OUT", "v_C * 10", "decimal", 18, 0),
    ]
    target = Table(
        "TGT_VARS",
        (
            Col("WIDGET_ID", "varchar2", 20),
            Col("A_OUT", "number(p,s)", 18, 0),
            Col("B_OUT", "number(p,s)", 18, 0),
            Col("C_OUT", "number(p,s)", 18, 0),
        ),
    )
    result = convert_xml(
        linear_folder([transformation("EXP_VARS", "Expression", ports)], target=target)
    )
    # qty 5: a=6, b=12, c=(12-6)*10=60. If v_A were inlined without parentheses,
    # v_B would be 5 + 1 * 2 = 7.
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == [
        ("W1", 6, 12, 60),
        ("W2", None, None, None),
        ("W3", 3, 6, 30),
        ("W4", 1, 2, 10),
    ]
    no_errors(result)


def test_output_ports_may_be_declared_between_variables():
    # evaluation order is port order; an output between two variables changes nothing here
    ports = [
        inp("QTY", "decimal", 10, 0),
        var("v_ONE", "QTY + 1"),
        out("FIRST_OUT", "v_ONE", "decimal", 18, 0),
        var("v_TWO", "v_ONE + 1"),
        io("WIDGET_ID", "string", 20),
        out("SECOND_OUT", "v_TWO", "decimal", 18, 0),
    ]
    target = Table(
        "TGT_MIXED",
        (
            Col("WIDGET_ID", "varchar2", 20),
            Col("FIRST_OUT", "number(p,s)", 18, 0),
            Col("SECOND_OUT", "number(p,s)", 18, 0),
        ),
    )
    result = convert_xml(
        linear_folder([transformation("EXP_MIXED", "Expression", ports)], target=target)
    )
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == [
        ("W1", 6, 7),
        ("W2", None, None),
        ("W3", 3, 4),
        ("W4", 1, 2),
    ]
    no_errors(result)


def test_unconnected_input_port_is_null_with_a_warning():
    step = Step(CALC, inputs={"IN_QTY": "QTY", "UNIT_PRICE": None})
    result = convert_xml(linear_folder([step], target=CALC_TARGET))
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    assert query.column("gross") == [None] * 4  # qty * NULL
    assert query.column("size_band") == ["big", "small", "small", "small"]  # unaffected
    warnings = issues_matching(
        result.issues,
        level="warning",
        code="UNCONNECTED_INPUT",
        transformation="EXP_CALC",
        port="UNIT_PRICE",
    )
    assert len(warnings) == 1, describe(result.issues)
    assert warnings[0].mapping == MAPPING
    no_errors(result)


def test_unconnected_passthrough_port_is_null_with_a_warning():
    step = Step(CALC, inputs={"IN_QTY": "QTY", "LABEL": None})
    result = convert_xml(linear_folder([step], target=CALC_TARGET))
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    assert query.column("label") == [None] * 4
    assert query.column("shout") == [None] * 4
    assert issues_matching(
        result.issues,
        level="warning",
        code="UNCONNECTED_INPUT",
        transformation="EXP_CALC",
        port="LABEL",
    )


def test_instance_name_differing_from_transformation_name_names_the_cte():
    step = Step(CALC, inputs={"IN_QTY": "QTY"}, instance="EXP_CALC_COPY2")
    result = convert_xml(linear_folder([step], target=CALC_TARGET))
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", "exp_calc_copy2", "final"]
    assert run_model(model.sql, WIDGET_TABLES).rows == CALC_EXPECTED
    no_errors(result)


def test_two_expressions_in_a_row_with_renames_between_them():
    first = transformation(
        "EXP_FIRST",
        "Expression",
        [
            io("WIDGET_ID", "string", 20),
            inp("QTY", "decimal", 10, 0),
            out("QTY_PLUS", "QTY + 100", "decimal", 10, 0),
        ],
    )
    second = transformation(
        "EXP_SECOND",
        "Expression",
        [
            io("ITEM", "string", 20),
            inp("N", "decimal", 10, 0),
            out("N_TWICE", "N * 2", "decimal", 10, 0),
        ],
    )
    target = Table(
        "TGT_CHAIN", (Col("ITEM_KEY", "varchar2", 20), Col("TOTAL", "number(p,s)", 10, 0))
    )
    xml = linear_folder(
        [first, Step(second, inputs={"ITEM": "WIDGET_ID", "N": "QTY_PLUS"})],
        target=target,
        target_links={"ITEM_KEY": "ITEM", "TOTAL": "N_TWICE"},
    )
    result = convert_xml(xml)
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", "exp_first", "exp_second", "final"]
    assert run_model(model.sql, WIDGET_TABLES).rows == [
        ("W1", 210),
        ("W2", None),
        ("W3", 204),
        ("W4", 200),
    ]
    no_errors(result)


def test_names_colliding_after_lower_casing_are_an_error():
    ports = [
        io("WIDGET_ID", "string", 20),
        inp("QTY", "decimal", 10, 0),
        out("Total", "QTY + 1", "decimal", 10, 0),
        out("TOTAL", "QTY + 2", "decimal", 10, 0),
    ]
    target = Table("TGT_CLASH", (Col("WIDGET_ID", "varchar2", 20), Col("TOTAL", "number", 10, 0)))
    result = convert_xml(
        linear_folder([transformation("EXP_CLASH", "Expression", ports)], target=target)
    )
    assert issues_matching(result.issues, level="error", code="IDENTIFIER_COLLISION"), describe(
        result.issues
    )


# --------------------------------------------------------------------------------------
# Filter
# --------------------------------------------------------------------------------------


def filter_result(condition: str):
    fil = transformation("FIL_WIDGETS", "Filter", WIDGET_PORTS, {"Filter Condition": condition})
    return convert_xml(linear_folder([fil]))


@pytest.mark.parametrize(
    ("condition", "kept"),
    [
        ("QTY > 1", ["W1", "W3"]),  # W2 has NULL qty: NULL condition drops the row
        ("QTY >= 0", ["W1", "W3", "W4"]),
        ("NOT QTY > 1", ["W4"]),  # NOT NULL is still NULL: W2 stays out
        ("ISNULL(QTY)", ["W2"]),
        ("NOT ISNULL(LABEL)", ["W1", "W2", "W4"]),
        ("LABEL != 'nut'", ["W1", "W4"]),  # NULL label: dropped
        ("LABEL = 'nut' OR QTY > 1", ["W1", "W2", "W3"]),  # true OR NULL is true
        ("LABEL = 'bolt' AND QTY > 1", ["W1"]),
        ("NOT ISNULL(LABEL) AND UNIT_PRICE * QTY > 0", ["W1"]),
        ("IIF(QTY > 1, 1, 0) = 1", ["W1", "W3"]),
        ("qty > 1 and label = 'bolt'", ["W1"]),  # case-insensitive ports and keywords
        ("1 = 1", ["W1", "W2", "W3", "W4"]),
        ("1 = 2", []),
    ],
)
def test_filter_condition(condition, kept):
    result = filter_result(condition)
    query = run_model(only_model(result).sql, WIDGET_TABLES)
    assert query.column("widget_id") == kept
    no_errors(result)


def test_filter_keeps_whole_rows_and_is_one_cte():
    result = filter_result("QTY > 1")
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", "fil_widgets", "final"]
    assert run_model(model.sql, WIDGET_TABLES).rows == sorted_rows([WIDGET_ROWS[0], WIDGET_ROWS[2]])


def test_filter_condition_uses_the_filters_own_port_names():
    # the connector renames QTY -> N and WIDGET_ID -> ITEM; the condition is written with N
    fil = transformation(
        "FIL_RENAMED",
        "Filter",
        [io("ITEM", "string", 20), io("N", "decimal", 10, 0)],
        {"Filter Condition": "N >= 2"},
    )
    target = Table("TGT_FILTERED", (Col("ITEM_KEY", "varchar2", 20), Col("UNITS", "number", 10, 0)))
    xml = linear_folder(
        [Step(fil, inputs={"ITEM": "WIDGET_ID", "N": "QTY"})],
        target=target,
        target_links={"ITEM_KEY": "ITEM", "UNITS": "N"},
    )
    result = convert_xml(xml)
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == [("W1", 5), ("W3", 2)]
    query = run_model(only_model(result).sql, WIDGET_TABLES, cte="fil_renamed")
    assert sorted(query.columns) == ["item", "n"]
    no_errors(result)


def test_filter_after_expression_can_use_a_computed_port():
    exp = transformation(
        "EXP_GROSS",
        "Expression",
        [
            io("WIDGET_ID", "string", 20),
            inp("QTY", "decimal", 10, 0),
            inp("UNIT_PRICE", "decimal", 12, 2),
            out("GROSS", "QTY * UNIT_PRICE", "decimal", 14, 2),
        ],
    )
    fil = transformation(
        "FIL_GROSS",
        "Filter",
        [io("WIDGET_ID", "string", 20), io("GROSS", "decimal", 14, 2)],
        {"Filter Condition": "GROSS > 0"},
    )
    target = Table(
        "TGT_GROSS", (Col("WIDGET_ID", "varchar2", 20), Col("GROSS", "number(p,s)", 14, 2))
    )
    result = convert_xml(linear_folder([exp, fil], target=target))
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == [("W1", 12.5)]
    no_errors(result)


# --------------------------------------------------------------------------------------
# Sorter
# --------------------------------------------------------------------------------------


def sorter(attributes: dict[str, str] | None = None, ports=None):
    default_ports = [
        io("WIDGET_ID", "string", 20, sort_key=False),
        io("LABEL", "string", 50, sort_key=True),
        io("QTY", "decimal", 10, 0, sort_key=True, sort_direction="DESCENDING"),
        io("UNIT_PRICE", "decimal", 12, 2, sort_key=False),
        io("MADE_ON", "date/time", 29, 9, sort_key=False),
    ]
    merged = {
        "Sorter Cache Size": "Auto",
        "Case Sensitive": "YES",
        "Work Directory": "$PMTempDir",
        "Distinct": "NO",
        "Null Treated Low": "NO",
        "Transformation Scope": "All Input",
        **(attributes or {}),
    }
    return transformation("SRT_WIDGETS", "Sorter", ports or default_ports, merged)


def test_sorter_is_a_passthrough_cte_without_order_by():
    result = convert_xml(linear_folder([sorter()]))
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", "srt_widgets", "final"]
    # CTE order is not guaranteed in SQL, so no ORDER BY may be emitted for a Sorter
    assert "order by" not in model.sql.lower()
    assert run_model(model.sql, WIDGET_TABLES).rows == sorted_rows(WIDGET_ROWS)
    no_errors(result)
    assert not issues_matching(result.issues, level="warning"), describe(result.issues)


def test_sorter_keeps_duplicates_by_default():
    result = convert_xml(linear_folder([sorter()]))
    assert run_model(only_model(result).sql, DUPLICATE_TABLES).rows == sorted_rows(DUPLICATE_ROWS)


def test_sorter_distinct_removes_duplicate_rows():
    result = convert_xml(linear_folder([sorter({"Distinct": "YES"})]))
    model = only_model(result)
    assert run_model(model.sql, DUPLICATE_TABLES).rows == sorted_rows(set(DUPLICATE_ROWS))
    assert "order by" not in model.sql.lower()
    no_errors(result)


def test_sorter_distinct_applies_to_the_sorter_ports_only():
    # Only LABEL goes through the Sorter, so distinct labels remain: bolt, nut, NULL.
    srt = sorter({"Distinct": "YES"}, ports=[io("LABEL", "string", 50, sort_key=True)])
    target = Table("TGT_LABELS", (Col("LABEL", "varchar2", 50),))
    result = convert_xml(linear_folder([srt], target=target))
    rows = run_model(only_model(result).sql, DUPLICATE_TABLES).rows
    assert rows == sorted_rows([("bolt",), ("nut",), (None,)])


def test_sorter_case_insensitive_is_reported_as_info():
    result = convert_xml(linear_folder([sorter({"Case Sensitive": "NO"})]))
    assert issues_matching(
        result.issues, level="info", code="SORTER_CASE_INSENSITIVE", transformation="SRT_WIDGETS"
    ), describe(result.issues)
    assert run_model(only_model(result).sql, WIDGET_TABLES).rows == sorted_rows(WIDGET_ROWS)
    no_errors(result)


def test_sorter_case_sensitive_is_not_reported():
    result = convert_xml(linear_folder([sorter({"Case Sensitive": "YES"})]))
    assert not issues_matching(result.issues, transformation="SRT_WIDGETS"), describe(result.issues)


# --------------------------------------------------------------------------------------
# Unsupported transformation types
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("type_", "name"),
    [("Rank", "RNK_TOP"), ("Sequence Generator", "SEQ_IDS"), ("Made Up Thing", "XYZ_THING")],
)
def test_unknown_transformation_type_gives_an_unsupported_cte_and_an_error(type_, name):
    unknown = transformation(name, type_, WIDGET_PORTS, {"Tracing Level": "Normal"})
    result = convert_xml(linear_folder([unknown]))  # must not raise
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", name.lower(), "final"]
    assert f"-- UNSUPPORTED: {type_}" in model.sql
    errors = issues_matching(
        result.issues, level="error", code="UNSUPPORTED_TRANSFORMATION", transformation=name
    )
    assert errors, describe(result.issues)
    assert all(e.mapping == MAPPING for e in errors)
    # `select * from <first upstream>`: the SQL still runs and passes the rows through
    assert run_model(model.sql, WIDGET_TABLES).rows == sorted_rows(WIDGET_ROWS)


def test_supported_transformations_around_an_unknown_one_are_still_converted():
    exp = transformation(
        "EXP_BEFORE",
        "Expression",
        [*WIDGET_PORTS[:2], inp("QTY", "decimal", 10, 0), out("QTY2", "QTY * 2", "decimal", 10, 0)],
    )
    unknown = transformation(
        "NRM_ODD",
        "Normalizer",
        [io("WIDGET_ID", "string", 20), io("LABEL", "string", 50), io("QTY2", "decimal", 10, 0)],
    )
    fil = transformation(
        "FIL_AFTER",
        "Filter",
        [io("WIDGET_ID", "string", 20), io("QTY2", "decimal", 10, 0)],
        {"Filter Condition": "QTY2 > 0"},
    )
    target = Table("TGT_AFTER", (Col("WIDGET_ID", "varchar2", 20), Col("QTY2", "number", 10, 0)))
    result = convert_xml(linear_folder([exp, unknown, fil], target=target))
    model = only_model(result)
    assert cte_names(model.sql) == ["sq_src_widgets", "exp_before", "nrm_odd", "fil_after", "final"]
    assert run_model(model.sql, WIDGET_TABLES).rows == [("W1", 10), ("W3", 4)]
    errors = issues_matching(result.issues, level="error")
    assert {str(e.transformation).upper() for e in errors} == {"NRM_ODD"}, describe(result.issues)
    assert {e.code for e in errors} == {"UNSUPPORTED_TRANSFORMATION"}


# --------------------------------------------------------------------------------------
# Several targets, several mappings, determinism
# --------------------------------------------------------------------------------------

BIG = Table("TGT_BIG_WIDGETS", WIDGET_COPY.columns, owner=None, dbd=None)
LABELS = Table(
    "TGT_WIDGET_LABELS",
    (Col("WIDGET_ID", "varchar2", 20), Col("SHOUT", "varchar2", 50)),
    owner=None,
    dbd=None,
)


def two_target_xml() -> str:
    """One SQ, two branches: FIL_BIG -> TGT_BIG_WIDGETS and EXP_SHOUT -> TGT_WIDGET_LABELS."""
    names = [c.name for c in WIDGETS.columns]
    mb = MappingBuilder("m_SYNTH_TWO")
    mb.source_instance("SRC_WIDGETS")
    mb.add(source_qualifier(WIDGETS), associated=["SRC_WIDGETS"])
    mb.add(transformation("FIL_BIG", "Filter", WIDGET_PORTS, {"Filter Condition": "QTY >= 2"}))
    mb.add(
        transformation(
            "EXP_SHOUT",
            "Expression",
            [
                io("WIDGET_ID", "string", 20),
                inp("LABEL", "string", 50),
                out("SHOUT", "UPPER(LABEL)"),
            ],
        )
    )
    mb.target_instance("TGT_BIG_WIDGETS")
    mb.target_instance("TGT_WIDGET_LABELS")
    mb.link("SRC_WIDGETS", SQ, names)
    mb.link(SQ, "FIL_BIG", names)
    mb.link(SQ, "EXP_SHOUT", ["WIDGET_ID", "LABEL"])
    mb.link("FIL_BIG", "TGT_BIG_WIDGETS", names)
    mb.link("EXP_SHOUT", "TGT_WIDGET_LABELS", ["WIDGET_ID", "SHOUT"])
    return folder_xml([WIDGETS], [BIG, LABELS], [mb])


def test_one_model_per_target_with_only_its_own_upstream():
    result = convert_xml(two_target_xml())
    models = {m.name: m for m in result.models}
    assert set(models) == {"tgt_big_widgets", "tgt_widget_labels"}
    assert all(m.mapping == "m_SYNTH_TWO" for m in result.models)
    # the shared SQ is repeated in each model; the other branch is not included
    assert cte_names(models["tgt_big_widgets"].sql) == ["sq_src_widgets", "fil_big", "final"]
    assert cte_names(models["tgt_widget_labels"].sql) == ["sq_src_widgets", "exp_shout", "final"]
    assert run_model(models["tgt_big_widgets"].sql, WIDGET_TABLES).column("widget_id") == [
        "W1",
        "W3",
    ]
    assert run_model(models["tgt_widget_labels"].sql, WIDGET_TABLES).rows == [
        ("W1", "BOLT"),
        ("W2", "NUT"),
        ("W3", None),
        ("W4", "GEAR"),
    ]
    no_errors(result)
    # the source table is listed once although two models read it
    assert len(result.sources) == 1


def test_models_of_several_mappings_are_all_converted():
    first = MappingBuilder("m_SYNTH_ONE")
    first.source_instance("SRC_WIDGETS")
    first.add(source_qualifier(WIDGETS), associated=["SRC_WIDGETS"])
    first.target_instance("TGT_WIDGET_COPY")
    names = [c.name for c in WIDGETS.columns]
    first.link("SRC_WIDGETS", SQ, names).link(SQ, "TGT_WIDGET_COPY", names)
    # the second mapping reads the first mapping's target -> ref()
    copy_as_source = Table("TGT_WIDGET_COPY", WIDGET_COPY.columns, owner="MART", dbd="DBD_Mart")
    second = MappingBuilder("m_SYNTH_SECOND")
    second.source_instance("TGT_WIDGET_COPY", dbd="DBD_Mart")
    second.add(source_qualifier(copy_as_source), associated=["TGT_WIDGET_COPY"])
    second.add(transformation("FIL_BIG", "Filter", WIDGET_PORTS, {"Filter Condition": "QTY >= 2"}))
    second.target_instance("TGT_BIG_WIDGETS")
    second.link("TGT_WIDGET_COPY", "SQ_TGT_WIDGET_COPY", names)
    second.link("SQ_TGT_WIDGET_COPY", "FIL_BIG", names).link("FIL_BIG", "TGT_BIG_WIDGETS", names)
    xml = folder_xml([WIDGETS, copy_as_source], [WIDGET_COPY, BIG], [first, second])

    result = convert_xml(xml)
    models = {m.name: m for m in result.models}
    assert {name: m.mapping for name, m in models.items()} == {
        "tgt_widget_copy": "m_SYNTH_ONE",
        "tgt_big_widgets": "m_SYNTH_SECOND",
    }
    downstream = models["tgt_big_widgets"]
    assert re.search(r"ref\(\s*'tgt_widget_copy'\s*\)", downstream.sql)
    assert "source(" not in downstream.sql
    # run the chain: the first model's rows are the second model's input
    first_rows = run_model(models["tgt_widget_copy"].sql, WIDGET_TABLES).rows
    tables = {"tgt_widget_copy": (WIDGETS_DDL, first_rows)}
    assert run_model(downstream.sql, tables).column("widget_id") == ["W1", "W3"]
    no_errors(result)


def test_conversion_is_deterministic():
    xml = two_target_xml()
    first = convert_xml(xml)
    second = convert_xml(xml)
    assert [(m.name, m.sql) for m in first.models] == [(m.name, m.sql) for m in second.models]
    assert describe(first.issues) == describe(second.issues)
    assert first.variables == second.variables


def test_converting_the_same_folder_object_twice_gives_identical_sql():
    step = Step(CALC, inputs={"IN_QTY": "QTY", "UNIT_PRICE": None})
    folder = parse_string(linear_folder([step], target=CALC_TARGET))
    first = convert(folder)
    second = convert(folder)  # convert() must not mutate the folder or keep state
    assert [m.sql for m in first.models] == [m.sql for m in second.models]
    assert describe(first.issues) == describe(second.issues)


def test_generated_sql_has_no_timestamps_or_absolute_paths():
    sql = only_model(convert_xml(linear_folder())).sql
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", sql)
    assert "/Users/" not in sql and "\\" not in sql
