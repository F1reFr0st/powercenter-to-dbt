"""Lint: crossed connectors (SPEC §3.5).

Two connectors into the same instance are crossed when port A feeds column B while port B
feeds column A (names compared case-insensitively). One warning per pair; the mapping is still
translated literally, i.e. the values really are swapped in the output.
"""

from __future__ import annotations

from decimal import Decimal

from helpers import (
    WIDGET_COPY,
    WIDGET_TABLES,
    Col,
    Step,
    Table,
    describe,
    inp,
    io,
    issues_matching,
    linear_folder,
    out,
    run_model,
    transformation,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

SAME = {c.name: c.name for c in WIDGET_COPY.columns}
# QTY and UNIT_PRICE are numeric on both sides, LABEL and WIDGET_ID are strings: swapping
# inside a pair still casts cleanly, so the swapped values are visible in the output.
SWAP_NUMBERS = {**SAME, "QTY": "UNIT_PRICE", "UNIT_PRICE": "QTY"}
SWAP_BOTH = {**SWAP_NUMBERS, "LABEL": "WIDGET_ID", "WIDGET_ID": "LABEL"}


def crossed(result, **filters):
    return issues_matching(result.issues, level="warning", code="CROSSED_CONNECTORS", **filters)


def convert_xml(xml: str):
    return convert(parse_string(xml))


def test_swapped_pair_into_a_target_is_reported_once():
    result = convert_xml(linear_folder(target_links=SWAP_NUMBERS))
    warnings = crossed(result)
    assert len(warnings) == 1, describe(result.issues)
    assert warnings[0].mapping == "m_SYNTH_WIDGETS"
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_swapped_pair_is_still_translated_literally():
    result = convert_xml(linear_folder(target_links=SWAP_NUMBERS))
    query = run_model(result.models[0].sql, WIDGET_TABLES)
    # W1: qty 5, unit_price 2.50 -> the target's qty holds the price (cast to number 10,0)
    # and unit_price holds the quantity
    assert query.column("unit_price") == [5, None, 2, 0]
    assert query.column("qty")[3] == Decimal("10")  # W4: price 10.00
    assert query.column("qty")[2] is None  # W3: no price


def test_two_swapped_pairs_give_two_warnings():
    result = convert_xml(linear_folder(target_links=SWAP_BOTH))
    assert len(crossed(result)) == 2, describe(result.issues)


def expression(inputs: dict[str, str | None], names=("QTY", "UNIT_PRICE")) -> str:
    first, second = names
    exp = transformation(
        "EXP_PRICED",
        "Expression",
        [
            io("WIDGET_ID", "string", 20),
            inp(first, "decimal", 10, 0),
            inp(second, "decimal", 12, 2),
            out("RATIO_BASE", f"{first} - {second}", "decimal", 14, 2),
        ],
    )
    target = Table(
        "TGT_PRICED", (Col("WIDGET_ID", "varchar2", 20), Col("RATIO_BASE", "number(p,s)", 14, 2))
    )
    return linear_folder([Step(exp, inputs=inputs)], target=target)


def test_swapped_pair_into_a_transformation_is_reported_once():
    result = convert_xml(expression({"QTY": "UNIT_PRICE", "UNIT_PRICE": "QTY"}))
    warnings = crossed(result, transformation="EXP_PRICED")
    assert len(warnings) == 1, describe(result.issues)
    assert len(crossed(result)) == 1
    # literal: the port QTY now carries the price -> price - qty
    rows = run_model(result.models[0].sql, WIDGET_TABLES).rows
    assert rows == [("W1", -2.5), ("W2", None), ("W3", None), ("W4", 10)]


def test_names_are_compared_case_insensitively():
    # the expression's ports are lower-case, the upstream fields upper-case
    xml = expression({"qty": "UNIT_PRICE", "unit_price": "QTY"}, names=("qty", "unit_price"))
    assert len(crossed(convert_xml(xml))) == 1


def test_straight_connectors_are_not_reported():
    assert crossed(convert_xml(linear_folder(target_links=SAME))) == []
    assert crossed(convert_xml(expression({}))) == []


def test_ordinary_renames_are_not_reported():
    target = Table(
        "TGT_RENAMED",
        (
            Col("ITEM_KEY", "varchar2", 20),
            Col("ITEM_LABEL", "varchar2", 50),
            Col("UNITS", "number(p,s)", 10, 0),
        ),
    )
    links = {"ITEM_KEY": "WIDGET_ID", "ITEM_LABEL": "LABEL", "UNITS": "QTY"}
    result = convert_xml(linear_folder(target=target, target_links=links))
    assert crossed(result) == [], describe(result.issues)


def test_one_sided_rename_onto_an_existing_name_is_not_reported():
    # QTY feeds UNIT_PRICE, but UNIT_PRICE does not feed QTY (QTY is fed by QTY as well)
    result = convert_xml(linear_folder(target_links={**SAME, "UNIT_PRICE": "QTY"}))
    assert crossed(result) == [], describe(result.issues)


def text_target(*names: str) -> Table:
    """All-varchar target, so any wiring of the widget columns casts cleanly."""
    return Table("TGT_ROTATED", tuple(Col(n, "varchar2", 50) for n in names))


def test_rotation_of_three_columns_is_one_cycle():
    # A -> B, B -> C, C -> A: no two connectors swap with each other, but the names form a cycle
    target = text_target("WIDGET_ID", "LABEL", "MADE_ON")
    links = {"WIDGET_ID": "LABEL", "LABEL": "MADE_ON", "MADE_ON": "WIDGET_ID"}
    result = convert_xml(linear_folder(target=target, target_links=links))
    warnings = crossed(result)
    assert len(warnings) == 1, describe(result.issues)
    # the warning lists the members of the cycle
    message = warnings[0].message.upper()
    assert all(name in message for name in ("WIDGET_ID", "LABEL", "MADE_ON")), message
    # still translated literally: the target's widget_id holds the label
    query = run_model(result.models[0].sql, WIDGET_TABLES)
    assert sorted(query.column("widget_id"), key=str) == sorted(
        ["bolt", "nut", None, "gear"], key=str
    )


def test_rotation_of_four_columns_is_one_cycle():
    target = text_target("WIDGET_ID", "LABEL", "QTY", "MADE_ON")
    links = {"WIDGET_ID": "LABEL", "LABEL": "QTY", "QTY": "MADE_ON", "MADE_ON": "WIDGET_ID"}
    result = convert_xml(linear_folder(target=target, target_links=links))
    assert len(crossed(result)) == 1, describe(result.issues)


def test_a_pair_and_a_rotation_are_two_cycles():
    target = text_target("WIDGET_ID", "LABEL", "QTY", "UNIT_PRICE", "MADE_ON")
    links = {
        "WIDGET_ID": "LABEL",
        "LABEL": "MADE_ON",
        "MADE_ON": "WIDGET_ID",
        "QTY": "UNIT_PRICE",
        "UNIT_PRICE": "QTY",
    }
    result = convert_xml(linear_folder(target=target, target_links=links))
    assert len(crossed(result)) == 2, describe(result.issues)


def test_rotation_into_a_transformation_is_one_cycle():
    exp = transformation(
        "EXP_ROTATED",
        "Expression",
        [io("WIDGET_ID", "string", 20), io("LABEL", "string", 50), io("MADE_ON", "string", 50)],
    )
    step = Step(exp, inputs={"WIDGET_ID": "LABEL", "LABEL": "MADE_ON", "MADE_ON": "WIDGET_ID"})
    result = convert_xml(linear_folder([step], target=text_target("WIDGET_ID", "LABEL", "MADE_ON")))
    assert len(crossed(result, transformation="EXP_ROTATED")) == 1, describe(result.issues)
    assert len(crossed(result)) == 1


def test_chain_that_does_not_close_is_not_a_cycle():
    # A -> B, B -> C, and C is fed by something outside the chain: a shift, not a rotation
    target = text_target("LABEL", "MADE_ON", "EXTRA")
    links = {"LABEL": "WIDGET_ID", "MADE_ON": "LABEL", "EXTRA": "MADE_ON"}
    result = convert_xml(linear_folder(target=target, target_links=links))
    assert crossed(result) == [], describe(result.issues)
