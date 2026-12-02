"""Joiner (SPEC §3.3), executed in DuckDB.

Two inputs with unmatched rows on both sides, a NULL key on both sides and one key that
matches twice:

    parts: P1 B1 bolt 5 | P2 B2 nut 3 | P3 B9 gear 1 | P4 NULL cog 7 | P5 B1 pin 2
    bins:  B1 front A1  | B2 back A2  | B3 spare A3  | NULL lost A0

As PowerCenter does, ports that exist on both sides share a base name and the second one gets
a numeric suffix (BIN_CODE / BIN_CODE1, LABEL / LABEL1). Both upstream CTEs expose a column
called bin_code and label, so the generated join has to qualify its columns.

Join type semantics (§3.3):
    Normal Join        inner
    Master Outer Join  keeps all DETAIL rows
    Detail Outer Join  keeps all MASTER rows
    Full Outer Join    keeps everything
A NULL key never matches, in PowerCenter and in SQL.
"""

from __future__ import annotations

import re

import pytest

from helpers import (
    Col,
    MappingBuilder,
    Table,
    describe,
    folder_xml,
    inp,
    io,
    issues_matching,
    master,
    out,
    run_model,
    sorted_rows,
    transformation,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

PARTS = Table(
    "SRC_PARTS",
    (
        Col("PART_ID", "varchar2", 20),
        Col("BIN_CODE", "varchar2", 10),
        Col("LABEL", "varchar2", 30),
        Col("QTY", "number(p,s)", 10, 0),
    ),
)
BINS = Table(
    "SRC_BINS",
    (Col("BIN_CODE", "varchar2", 10), Col("LABEL", "varchar2", 30), Col("AISLE", "varchar2", 5)),
)
TARGET = Table(
    "TGT_PART_BINS",
    (
        Col("PART_ID", "varchar2", 20),
        Col("PART_BIN", "varchar2", 10),
        Col("PART_LABEL", "varchar2", 30),
        Col("QTY", "number(p,s)", 10, 0),
        Col("BIN_CODE", "varchar2", 10),
        Col("BIN_LABEL", "varchar2", 30),
        Col("AISLE", "varchar2", 5),
    ),
    owner=None,
    dbd=None,
)
PART_ROWS = [
    ("P1", "B1", "bolt", 5),
    ("P2", "B2", "nut", 3),
    ("P3", "B9", "gear", 1),
    ("P4", None, "cog", 7),
    ("P5", "B1", "pin", 2),
]
BIN_ROWS = [
    ("B1", "front", "A1"),
    ("B2", "back", "A2"),
    ("B3", "spare", "A3"),
    (None, "lost", "A0"),
]
TABLES = {
    "landing.src_parts": (
        "part_id varchar, bin_code varchar, label varchar, qty integer",
        PART_ROWS,
    ),
    "landing.src_bins": ("bin_code varchar, label varchar, aisle varchar", BIN_ROWS),
}

MATCHED = [
    ("P1", "B1", "bolt", 5, "B1", "front", "A1"),
    ("P2", "B2", "nut", 3, "B2", "back", "A2"),
    ("P5", "B1", "pin", 2, "B1", "front", "A1"),
]
ONLY_PARTS = [
    ("P3", "B9", "gear", 1, None, None, None),
    ("P4", None, "cog", 7, None, None, None),
]
ONLY_BINS = [
    (None, None, None, None, "B3", "spare", "A3"),
    (None, None, None, None, None, "lost", "A0"),
]

PART_FIELDS = ["PART_ID", "BIN_CODE", "LABEL", "QTY"]
BIN_FIELDS = ["BIN_CODE", "LABEL", "AISLE"]


def join_xml(
    join_type: str,
    condition: str,
    master_side: str = "bins",
    master_first: bool = False,
    name: str = "JNR_PARTS_BINS",
    case_sensitive: str = "YES",
) -> str:
    """Joiner of parts and bins.

    ``master_side`` says which input is wired to the MASTER ports. The side whose ports are
    declared second gets the suffixed names, as in a real export; the join key of the master
    side is always BIN_CODE1 so that the same condition text works for both layouts.
    """
    if master_side == "bins":
        detail_ports = [
            io("PART_ID", "string", 20),
            io("BIN_CODE", "string", 10),
            io("LABEL", "string", 30),
            io("QTY", "decimal", 10, 0),
        ]
        master_ports = [
            master("BIN_CODE1", "string", 10),
            master("LABEL1", "string", 30),
            master("AISLE", "string", 5),
        ]
        detail_sq, detail_links = "SQ_SRC_PARTS", dict(zip(PART_FIELDS, PART_FIELDS, strict=True))
        master_sq = "SQ_SRC_BINS"
        master_links = {"BIN_CODE": "BIN_CODE1", "LABEL": "LABEL1", "AISLE": "AISLE"}
        target_links = {
            "PART_ID": "PART_ID",
            "PART_BIN": "BIN_CODE",
            "PART_LABEL": "LABEL",
            "QTY": "QTY",
            "BIN_CODE": "BIN_CODE1",
            "BIN_LABEL": "LABEL1",
            "AISLE": "AISLE",
        }
    else:
        detail_ports = [
            io("BIN_CODE", "string", 10),
            io("LABEL", "string", 30),
            io("AISLE", "string", 5),
        ]
        master_ports = [
            master("PART_ID", "string", 20),
            master("BIN_CODE1", "string", 10),
            master("LABEL1", "string", 30),
            master("QTY", "decimal", 10, 0),
        ]
        detail_sq, detail_links = "SQ_SRC_BINS", dict(zip(BIN_FIELDS, BIN_FIELDS, strict=True))
        master_sq = "SQ_SRC_PARTS"
        master_links = {
            "PART_ID": "PART_ID",
            "BIN_CODE": "BIN_CODE1",
            "LABEL": "LABEL1",
            "QTY": "QTY",
        }
        target_links = {
            "PART_ID": "PART_ID",
            "PART_BIN": "BIN_CODE1",
            "PART_LABEL": "LABEL1",
            "QTY": "QTY",
            "BIN_CODE": "BIN_CODE",
            "BIN_LABEL": "LABEL",
            "AISLE": "AISLE",
        }
    ports = master_ports + detail_ports if master_first else detail_ports + master_ports
    joiner = transformation(
        name,
        "Joiner",
        ports,
        {
            "Case Sensitive String Comparison": case_sensitive,
            "Cache Directory": "$PMCacheDir",
            "Join Condition": condition,
            "Join Type": join_type,
            "Null ordering in master": "Null Is Highest Value",
            "Null ordering in detail": "Null Is Highest Value",
            "Sorted Input": "NO",
        },
    )
    mb = MappingBuilder("m_SYNTH_JOIN")
    if master_side == "bins":
        first, second = (BINS, PARTS) if master_first else (PARTS, BINS)
    else:
        first, second = (PARTS, BINS) if master_first else (BINS, PARTS)
    mb.source(first)
    mb.source(second)
    mb.add(joiner)
    wiring = [(detail_sq, detail_links), (master_sq, master_links)]
    for sq, links in reversed(wiring) if master_first else wiring:
        mb.link(sq, name, links)
    mb.target(TARGET, name, target_links)
    return folder_xml([PARTS, BINS], [TARGET], [mb])


def convert_xml(xml: str):
    return convert(parse_string(xml))


def only_model(result):
    assert len(result.models) == 1, [m.name for m in result.models]
    return result.models[0]


# what survives, by (master side, join type)
EXPECTED = {
    ("bins", "Normal Join"): MATCHED,
    ("bins", "Master Outer Join"): MATCHED + ONLY_PARTS,  # all detail rows = parts
    ("bins", "Detail Outer Join"): MATCHED + ONLY_BINS,  # all master rows = bins
    ("bins", "Full Outer Join"): MATCHED + ONLY_PARTS + ONLY_BINS,
    ("parts", "Normal Join"): MATCHED,
    ("parts", "Master Outer Join"): MATCHED + ONLY_BINS,  # all detail rows = bins
    ("parts", "Detail Outer Join"): MATCHED + ONLY_PARTS,  # all master rows = parts
    ("parts", "Full Outer Join"): MATCHED + ONLY_PARTS + ONLY_BINS,
}


@pytest.mark.parametrize("master_first", [False, True], ids=["detail-first", "master-first"])
@pytest.mark.parametrize(
    "condition", ["BIN_CODE1 = BIN_CODE", "BIN_CODE = BIN_CODE1"], ids=["m=d", "d=m"]
)
@pytest.mark.parametrize(("master_side", "join_type"), list(EXPECTED))
def test_join_types(master_side, join_type, condition, master_first):
    result = convert_xml(join_xml(join_type, condition, master_side, master_first))
    rows = run_model(only_model(result).sql, TABLES).rows
    assert rows == sorted_rows(EXPECTED[(master_side, join_type)])
    assert not issues_matching(result.issues, level="error"), describe(result.issues)
    assert not issues_matching(result.issues, level="warning"), describe(result.issues)


@pytest.mark.parametrize(
    ("join_type", "keyword"),
    [
        ("Normal Join", "inner join"),
        ("Master Outer Join", "left join"),
        ("Detail Outer Join", "right join"),
        ("Full Outer Join", "full outer join"),
    ],
)
def test_join_sql_shape(join_type, keyword):
    # §3.3: from <detail> as d <join> <master> as m on <condition>
    sql = only_model(convert_xml(join_xml(join_type, "BIN_CODE1 = BIN_CODE"))).sql.lower()
    pattern = rf"from\s+sq_src_parts\s+as\s+d\s+{keyword}\s+sq_src_bins\s+as\s+m\s+on\s"
    assert re.search(pattern, sql), sql


def test_joiner_is_one_cte_named_after_the_instance_exposing_its_output_ports():
    model = only_model(convert_xml(join_xml("Normal Join", "BIN_CODE1 = BIN_CODE")))
    names = re.findall(r"(?:\bwith|,)\s*(\w+)\s+as\s*\(", model.sql, flags=re.IGNORECASE)
    assert sorted(names[:2]) == ["sq_src_bins", "sq_src_parts"]
    assert names[2:] == ["jnr_parts_bins", "final"]
    query = run_model(model.sql, TABLES, cte="jnr_parts_bins")
    assert sorted(query.columns) == sorted(
        ["part_id", "bin_code", "label", "qty", "bin_code1", "label1", "aisle"]
    )


def test_join_condition_with_two_keys():
    # no original part has the label of its bin; P6 is added with bin B2 and label 'back'
    tables = {
        "landing.src_parts": (
            TABLES["landing.src_parts"][0],
            [*PART_ROWS, ("P6", "B2", "back", 9)],
        ),
        "landing.src_bins": TABLES["landing.src_bins"],
    }
    xml = join_xml("Normal Join", "BIN_CODE1 = BIN_CODE AND LABEL = LABEL1")
    result = convert_xml(xml)
    rows = run_model(only_model(result).sql, tables).rows
    assert rows == [("P6", "B2", "back", 9, "B2", "back", "A2")]
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_join_condition_keywords_and_ports_are_case_insensitive():
    result = convert_xml(join_xml("Master Outer Join", "bin_code1 = Bin_Code"))
    rows = run_model(only_model(result).sql, TABLES).rows
    assert rows == sorted_rows(MATCHED + ONLY_PARTS)


def test_expression_after_an_outer_join_sees_nulls_from_the_missing_side():
    joiner = transformation(
        "JNR_PARTS_BINS",
        "Joiner",
        [
            io("PART_ID", "string", 20),
            io("BIN_CODE", "string", 10),
            master("BIN_CODE1", "string", 10),
            master("AISLE", "string", 5),
        ],
        {"Join Condition": "BIN_CODE = BIN_CODE1", "Join Type": "Master Outer Join"},
    )
    exp = transformation(
        "EXP_AISLE",
        "Expression",
        [
            io("PART_ID", "string", 20),
            inp("AISLE", "string", 5),
            inp("BIN_CODE1", "string", 10),
            out("AISLE_OR_NONE", "IIF(ISNULL(BIN_CODE1), 'none', AISLE)", "string", 5),
        ],
    )
    target = Table(
        "TGT_AISLES", (Col("PART_ID", "varchar2", 20), Col("AISLE_OR_NONE", "varchar2", 5))
    )
    mb = MappingBuilder("m_SYNTH_JOIN")
    mb.source(PARTS)
    mb.source(BINS)
    mb.add(joiner)
    mb.link("SQ_SRC_PARTS", "JNR_PARTS_BINS", ["PART_ID", "BIN_CODE"])
    mb.link("SQ_SRC_BINS", "JNR_PARTS_BINS", {"BIN_CODE": "BIN_CODE1", "AISLE": "AISLE"})
    mb.step(exp, "JNR_PARTS_BINS")
    mb.target(target, "EXP_AISLE")
    result = convert_xml(folder_xml([PARTS, BINS], [target], [mb]))
    rows = run_model(only_model(result).sql, TABLES).rows
    assert rows == [("P1", "A1"), ("P2", "A2"), ("P3", "none"), ("P4", "none"), ("P5", "A1")]
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_two_joiners_in_a_row():
    # (parts join bins) join bins again on the aisle: each Joiner is its own CTE with d/m aliases
    first = transformation(
        "JNR_FIRST",
        "Joiner",
        [
            io("PART_ID", "string", 20),
            io("BIN_CODE", "string", 10),
            master("BIN_CODE1", "string", 10),
            master("AISLE", "string", 5),
        ],
        {"Join Condition": "BIN_CODE1 = BIN_CODE", "Join Type": "Normal Join"},
    )
    second = transformation(
        "JNR_SECOND",
        "Joiner",
        [
            master("PART_ID", "string", 20),
            master("AISLE", "string", 5),
            io("AISLE1", "string", 5),
            io("LABEL", "string", 30),
        ],
        {"Join Condition": "AISLE = AISLE1", "Join Type": "Detail Outer Join"},
    )
    target = Table(
        "TGT_TWICE",
        (Col("PART_ID", "varchar2", 20), Col("AISLE", "varchar2", 5), Col("LABEL", "varchar2", 30)),
    )
    mb = MappingBuilder("m_SYNTH_JOIN")
    mb.source(PARTS)
    mb.source(BINS)
    mb.source(BINS, instance="SRC_BINS1", sq_name="SQ_SRC_BINS1")
    mb.add(first)
    mb.link("SQ_SRC_PARTS", "JNR_FIRST", ["PART_ID", "BIN_CODE"])
    mb.link("SQ_SRC_BINS", "JNR_FIRST", {"BIN_CODE": "BIN_CODE1", "AISLE": "AISLE"})
    mb.add(second)
    mb.link("JNR_FIRST", "JNR_SECOND", ["PART_ID", "AISLE"])  # master side
    mb.link("SQ_SRC_BINS1", "JNR_SECOND", {"AISLE": "AISLE1", "LABEL": "LABEL"})  # detail side
    mb.target(target, "JNR_SECOND")
    result = convert_xml(folder_xml([PARTS, BINS], [target], [mb]))
    rows = run_model(only_model(result).sql, TABLES).rows
    # Detail Outer keeps all master rows (the three matched parts); every aisle finds its bin
    assert rows == [("P1", "A1", "front"), ("P2", "A2", "back"), ("P5", "A1", "front")]
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_unknown_join_type_is_an_error_issue():
    join_type = "Sideways Join"
    result = convert_xml(join_xml(join_type, "BIN_CODE1 = BIN_CODE"))  # must not raise
    errors = issues_matching(
        result.issues, level="error", code="JOIN_TYPE_UNKNOWN", transformation="JNR_PARTS_BINS"
    )
    assert len(errors) == 1, describe(result.issues)
    assert errors[0].mapping == "m_SYNTH_JOIN"
    assert [m.name for m in result.models] == ["tgt_part_bins"]  # still emitted


def test_join_conversion_is_deterministic():
    xml = join_xml("Full Outer Join", "BIN_CODE1 = BIN_CODE")
    assert only_model(convert_xml(xml)).sql == only_model(convert_xml(xml)).sql
