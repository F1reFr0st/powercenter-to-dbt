"""Router and Union (SPEC §3.3), executed in DuckDB.

Router input (the Router's own port for QTY is called N):

    R1  n 5     -> G_BIG
    R2  n NULL  -> default only (both conditions are NULL)
    R3  n 2     -> G_BIG and G_EVEN (a row can go to several groups)
    R4  n 0     -> G_EVEN
    R5  n 1     -> default (both conditions are false)

    G_BIG:  N >= 2        G_EVEN:  N % 2 = 0        DEFAULT1: none of the above is true
"""

from __future__ import annotations

import re

import pytest

from helpers import (
    WIDGETS,
    WIDGETS_DDL,
    Col,
    MappingBuilder,
    P,
    Table,
    describe,
    folder_xml,
    group_xml,
    issues_matching,
    run_model,
    sorted_rows,
    transformation,
)
from pc2dbt.convert import convert
from pc2dbt.parser import parse_string

ROWS = [
    ("R1", "a", 5, None, None),
    ("R2", "b", None, None, None),
    ("R3", "c", 2, None, None),
    ("R4", "d", 0, None, None),
    ("R5", "e", 1, None, None),
]
TABLES = {"landing.src_widgets": (WIDGETS_DDL, ROWS)}
SQ = "SQ_SRC_WIDGETS"

BIG_ROWS = [("R1", "a", 5), ("R3", "c", 2)]
EVEN_ROWS = [("R3", "c", 2), ("R4", "d", 0)]
REST_ROWS = [("R2", "b", None), ("R5", "e", 1)]

OUT_COLS = (
    Col("WIDGET_ID", "varchar2", 20),
    Col("LABEL", "varchar2", 50),
    Col("QTY", "number(p,s)", 10, 0),
)


def out_table(name: str) -> Table:
    return Table(name, OUT_COLS, owner=None, dbd=None)


def rport(name: str, group: str, ref: str | None, datatype: str = "string", precision: int = 50):
    return P(name, datatype, precision, 0, "OUTPUT" if ref else "INPUT", group=group, ref_field=ref)


def router(big: str = "N >= 2", even: str = "N % 2 = 0"):
    """Three output groups. Port names and port order differ per group on purpose, so that the
    only reliable way from an output port back to its input port is REF_FIELD."""
    return transformation(
        "RTR_SIZE",
        "Router",
        [
            rport("WIDGET_ID", "INPUT", None, "string", 20),
            rport("LABEL", "INPUT", None),
            rport("N", "INPUT", None, "decimal", 10),
            # G_BIG: the suffix style PowerCenter generates
            rport("WIDGET_ID1", "G_BIG", "WIDGET_ID", "string", 20),
            rport("LABEL1", "G_BIG", "LABEL"),
            rport("N1", "G_BIG", "N", "decimal", 10),
            # G_EVEN: renamed by hand, in another order
            rport("EVEN_N", "G_EVEN", "N", "decimal", 10),
            rport("EVEN_KEY", "G_EVEN", "WIDGET_ID", "string", 20),
            rport("EVEN_LABEL", "G_EVEN", "LABEL"),
            # default group
            rport("LABEL2", "DEFAULT1", "LABEL"),
            rport("N2", "DEFAULT1", "N", "decimal", 10),
            rport("WIDGET_ID2", "DEFAULT1", "WIDGET_ID", "string", 20),
        ],
        {"Tracing Level": "Normal"},
        groups=(
            group_xml("INPUT", "INPUT", 1),
            group_xml("G_BIG", "OUTPUT", 2, big + "\r\n"),  # exports often end with CR LF
            group_xml("DEFAULT1", "OUTPUT/DEFAULT", 4),
            group_xml("G_EVEN", "OUTPUT", 3, even),
        ),
    )


GROUP_LINKS = {
    "G_BIG": {"WIDGET_ID": "WIDGET_ID1", "LABEL": "LABEL1", "QTY": "N1"},
    "G_EVEN": {"WIDGET_ID": "EVEN_KEY", "LABEL": "EVEN_LABEL", "QTY": "EVEN_N"},
    "DEFAULT1": {"WIDGET_ID": "WIDGET_ID2", "LABEL": "LABEL2", "QTY": "N2"},
}
GROUP_TARGETS = {"G_BIG": "TGT_BIG", "G_EVEN": "TGT_EVEN", "DEFAULT1": "TGT_REST"}


def router_builder(rtr=None) -> MappingBuilder:
    mb = MappingBuilder("m_SYNTH_ROUTE")
    mb.source(WIDGETS)
    mb.step(rtr or router(), SQ, inputs={"N": "QTY"})
    return mb


def router_xml(connected: tuple[str, ...] = ("G_BIG", "G_EVEN", "DEFAULT1"), rtr=None) -> str:
    """Each connected group feeds its own target."""
    mb = router_builder(rtr)
    targets = []
    for group in connected:
        table = out_table(GROUP_TARGETS[group])
        targets.append(table)
        mb.target(table, "RTR_SIZE", GROUP_LINKS[group])
    return folder_xml([WIDGETS], targets, [mb])


def convert_xml(xml: str):
    return convert(parse_string(xml))


def models_of(result) -> dict:
    return {m.name: m for m in result.models}


def cte_names(sql: str) -> list[str]:
    return re.findall(r"(?:\bwith|,)\s*(\w+)\s+as\s*\(", sql, flags=re.IGNORECASE)


def no_problems(result) -> None:
    assert not issues_matching(result.issues, level="error"), describe(result.issues)
    assert not issues_matching(result.issues, level="warning"), describe(result.issues)


# --------------------------------------------------------------------------------------
# Router
# --------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def routed():
    return convert_xml(router_xml())


@pytest.mark.parametrize(
    ("model", "expected"),
    [("tgt_big", BIG_ROWS), ("tgt_even", EVEN_ROWS), ("tgt_rest", REST_ROWS)],
)
def test_router_groups_feed_their_targets(routed, model, expected):
    query = run_model(models_of(routed)[model].sql, TABLES)
    assert query.columns == ["widget_id", "label", "qty"]
    assert query.rows == sorted_rows(expected)


def test_router_raises_no_issues(routed):
    no_problems(routed)


def test_row_matching_two_groups_goes_to_both(routed):
    models = models_of(routed)
    assert "R3" in run_model(models["tgt_big"].sql, TABLES).column("widget_id")
    assert "R3" in run_model(models["tgt_even"].sql, TABLES).column("widget_id")
    assert "R3" not in run_model(models["tgt_rest"].sql, TABLES).column("widget_id")


def test_null_condition_goes_to_the_default_group_only(routed):
    models = models_of(routed)
    assert "R2" in run_model(models["tgt_rest"].sql, TABLES).column("widget_id")
    assert "R2" not in run_model(models["tgt_big"].sql, TABLES).column("widget_id")
    assert "R2" not in run_model(models["tgt_even"].sql, TABLES).column("widget_id")


def test_every_row_reaches_at_least_one_group(routed):
    seen = set()
    for model in routed.models:
        seen |= set(run_model(model.sql, TABLES).column("widget_id"))
    assert seen == {"R1", "R2", "R3", "R4", "R5"}


@pytest.mark.parametrize(
    ("model", "cte"),
    [
        ("tgt_big", "rtr_size__g_big"),
        ("tgt_even", "rtr_size__g_even"),
        ("tgt_rest", "rtr_size__default1"),
    ],
)
def test_router_contributes_one_cte_per_used_group(routed, model, cte):
    sql = models_of(routed)[model].sql
    # §3.1: <instance>__<group>, lower-case; the other groups are not upstream of this target
    assert cte_names(sql) == ["sq_src_widgets", cte, "final"]
    for other in {"rtr_size__g_big", "rtr_size__g_even", "rtr_size__default1"} - {cte}:
        assert other not in sql


def test_router_group_cte_exposes_the_group_ports(routed):
    sql = models_of(routed)["tgt_even"].sql
    query = run_model(sql, TABLES, cte="rtr_size__g_even")
    assert sorted(query.columns) == ["even_key", "even_label", "even_n"]
    # resolved through REF_FIELD: even_n is N, even_key is WIDGET_ID
    rows = run_model(
        sql, TABLES, cte="rtr_size__g_even", select="even_key, even_label, even_n"
    ).rows
    assert rows == sorted_rows(EVEN_ROWS)


def test_default_group_follows_the_documented_shape(routed):
    sql = models_of(routed)["tgt_rest"].sql.lower()
    assert re.search(r"where\s+not\s*\(\s*coalesce\(", sql), sql
    assert sql.count("coalesce(") == 2  # one per conditional group, connected or not


@pytest.mark.parametrize("group", ["G_BIG", "G_EVEN", "DEFAULT1"])
def test_unconnected_groups_produce_no_cte_and_no_model(group):
    result = convert_xml(router_xml(connected=(group,)))
    assert [m.name for m in result.models] == [GROUP_TARGETS[group].lower()]
    sql = result.models[0].sql
    assert cte_names(sql) == ["sq_src_widgets", f"rtr_size__{group.lower()}", "final"]
    expected = {"G_BIG": BIG_ROWS, "G_EVEN": EVEN_ROWS, "DEFAULT1": REST_ROWS}[group]
    assert run_model(sql, TABLES).rows == sorted_rows(expected)
    no_problems(result)


def test_default_group_counts_conditions_of_unconnected_groups_too():
    # Only the default group is wired. It must still exclude rows of G_BIG and G_EVEN.
    result = convert_xml(router_xml(connected=("DEFAULT1",)))
    assert run_model(result.models[0].sql, TABLES).column("widget_id") == ["R2", "R5"]


def test_router_conditions_may_use_and_or_and_functions():
    rtr = router(big="NOT ISNULL(N) AND (N >= 5 OR LABEL = 'c')", even="IIF(N = 0, 1, 0) = 1")
    result = convert_xml(router_xml(rtr=rtr))
    models = models_of(result)
    assert run_model(models["tgt_big"].sql, TABLES).column("widget_id") == ["R1", "R3"]
    assert run_model(models["tgt_even"].sql, TABLES).column("widget_id") == ["R4"]
    # R2 (NULL) and R5 match nothing
    assert run_model(models["tgt_rest"].sql, TABLES).column("widget_id") == ["R2", "R5"]
    no_problems(result)


def test_router_with_a_condition_that_is_never_true_sends_everything_to_default():
    result = convert_xml(router_xml(rtr=router(big="1 = 2", even="N > 100")))
    models = models_of(result)
    assert run_model(models["tgt_big"].sql, TABLES).rows == []
    assert run_model(models["tgt_rest"].sql, TABLES).column("widget_id") == [
        "R1",
        "R2",
        "R3",
        "R4",
        "R5",
    ]


# --------------------------------------------------------------------------------------
# Router -> Union (three inputs)
# --------------------------------------------------------------------------------------


def uport(name: str, group: str, datatype: str = "string", precision: int = 50):
    return P(name, datatype, precision, 0, "OUTPUT" if group == "OUTPUT" else "INPUT", group=group)


UNION_ATTRIBUTES = {
    "Language": "C++",
    "Module Identifier": "pmuniontrans",
    "Class Name": "pmuniontrans",
    "Is Active": "YES",
    "Output Is Deterministic": "YES",
}


def union_of_router_groups() -> str:
    union = transformation(
        "UN_ALL",
        "Custom Transformation",
        [
            uport("WIDGET_ID", "OUTPUT", "string", 20),
            uport("LABEL", "OUTPUT"),
            uport("QTY", "OUTPUT", "decimal", 10),
            uport("WIDGET_ID1", "BIG", "string", 20),
            uport("LABEL1", "BIG"),
            uport("QTY1", "BIG", "decimal", 10),
            # input ports of this group are in another order than the output ports
            uport("QTY2", "EVEN", "decimal", 10),
            uport("WIDGET_ID2", "EVEN", "string", 20),
            uport("LABEL2", "EVEN"),
            uport("LABEL3", "REST"),
            uport("QTY3", "REST", "decimal", 10),
            uport("WIDGET_ID3", "REST", "string", 20),
        ],
        UNION_ATTRIBUTES,
        groups=(
            group_xml("OUTPUT", "OUTPUT", 1),
            group_xml("BIG", "INPUT", 2),
            group_xml("EVEN", "INPUT", 3),
            group_xml("REST", "INPUT", 4),
        ),
        field_deps=tuple(
            (f"{base}{n}", base) for base in ("WIDGET_ID", "LABEL", "QTY") for n in (1, 2, 3)
        ),
        template="Union Transformation",
    )
    mb = router_builder()
    mb.add(union)
    mb.link("RTR_SIZE", "UN_ALL", {"WIDGET_ID1": "WIDGET_ID1", "LABEL1": "LABEL1", "N1": "QTY1"})
    mb.link(
        "RTR_SIZE", "UN_ALL", {"EVEN_KEY": "WIDGET_ID2", "EVEN_LABEL": "LABEL2", "EVEN_N": "QTY2"}
    )
    mb.link("RTR_SIZE", "UN_ALL", {"WIDGET_ID2": "WIDGET_ID3", "LABEL2": "LABEL3", "N2": "QTY3"})
    target = out_table("TGT_ALL")
    mb.target(target, "UN_ALL")
    return folder_xml([WIDGETS], [target], [mb])


def test_union_of_three_router_groups_keeps_duplicates():
    result = convert_xml(union_of_router_groups())
    assert [m.name for m in result.models] == ["tgt_all"]
    query = run_model(result.models[0].sql, TABLES)
    # R3 is in G_BIG and G_EVEN: union all keeps both copies
    assert query.rows == sorted_rows(BIG_ROWS + EVEN_ROWS + REST_ROWS)
    assert query.column("widget_id").count("R3") == 2
    no_problems(result)


def test_union_and_router_ctes_in_topological_order():
    sql = convert_xml(union_of_router_groups()).models[0].sql
    names = cte_names(sql)
    assert names[0] == "sq_src_widgets"
    assert sorted(names[1:4]) == ["rtr_size__default1", "rtr_size__g_big", "rtr_size__g_even"]
    assert names[4:] == ["un_all", "final"]
    assert sql.lower().count("union all") == 2
    assert not re.search(r"\bunion\s+(?!all)", sql.lower())


def test_union_branches_follow_group_order():
    # §3.3: in group ORDER -> BIG, EVEN, REST
    sql = convert_xml(union_of_router_groups()).models[0].sql.lower()
    body = sql[sql.index("un_all as (") :]
    positions = [body.index(f"from rtr_size__{g}") for g in ("g_big", "g_even", "default1")]
    assert positions == sorted(positions)


# --------------------------------------------------------------------------------------
# Union of two sources
# --------------------------------------------------------------------------------------

GADGETS = Table(
    "SRC_GADGETS", (Col("GADGET_ID", "varchar2", 20), Col("WEIGHT", "number(p,s)", 10, 0))
)
ITEMS = Table(
    "TGT_ITEMS",
    (Col("ITEM_ID", "varchar2", 20), Col("AMOUNT", "number(p,s)", 10, 0)),
    owner=None,
    dbd=None,
)
GADGET_ROWS = [("G1", 7), ("R1", 5), ("G3", None)]  # ("R1", 5) also comes from the widgets
TWO_TABLES = {**TABLES, "landing.src_gadgets": ("gadget_id varchar, weight integer", GADGET_ROWS)}
WIDGET_ITEMS = [("R1", 5), ("R2", None), ("R3", 2), ("R4", 0), ("R5", 1)]

ALL_DEPS = (
    ("ITEM_B", "ITEM_ID"),
    ("AMOUNT_A", "AMOUNT"),
    ("AMOUNT_B", "AMOUNT"),
    ("ITEM_A", "ITEM_ID"),
)


def two_source_union(field_deps, group_a_ports, link_a) -> str:
    union = transformation(
        "UN_ITEMS",
        "Custom Transformation",
        [
            uport("ITEM_ID", "OUTPUT", "string", 20),
            uport("AMOUNT", "OUTPUT", "decimal", 10),
            *group_a_ports,
            uport("ITEM_B", "FROM_GADGETS", "string", 20),
            uport("AMOUNT_B", "FROM_GADGETS", "decimal", 10),
        ],
        UNION_ATTRIBUTES,
        groups=(
            group_xml("OUTPUT", "OUTPUT", 1),
            group_xml("FROM_WIDGETS", "INPUT", 2),
            group_xml("FROM_GADGETS", "INPUT", 3),
        ),
        field_deps=field_deps,
        template="Union Transformation",
    )
    mb = MappingBuilder("m_SYNTH_UNION")
    mb.source(WIDGETS)
    mb.source(GADGETS)
    mb.add(union)
    mb.link(SQ, "UN_ITEMS", link_a)
    mb.link("SQ_SRC_GADGETS", "UN_ITEMS", {"GADGET_ID": "ITEM_B", "WEIGHT": "AMOUNT_B"})
    mb.target(ITEMS, "UN_ITEMS")
    return folder_xml([WIDGETS, GADGETS], [ITEMS], [mb])


def test_union_maps_ports_by_field_dependency_not_by_position():
    # Group FROM_WIDGETS declares AMOUNT_A before ITEM_A. By position the widget id would land
    # in AMOUNT (and fail the numeric cast); FIELDDEPENDENCY says otherwise.
    ports = [
        uport("AMOUNT_A", "FROM_WIDGETS", "decimal", 10),
        uport("ITEM_A", "FROM_WIDGETS", "string", 20),
    ]
    xml = two_source_union(ALL_DEPS, ports, {"WIDGET_ID": "ITEM_A", "QTY": "AMOUNT_A"})
    result = convert_xml(xml)
    query = run_model(result.models[0].sql, TWO_TABLES)
    assert query.columns == ["item_id", "amount"]
    assert query.rows == sorted_rows(WIDGET_ITEMS + GADGET_ROWS)
    assert query.rows.count(("R1", 5)) == 2  # the same row from both inputs is kept twice
    assert cte_names(result.models[0].sql)[-2:] == ["un_items", "final"]
    assert result.models[0].sql.lower().count("union all") == 1
    no_problems(result)


def test_union_falls_back_to_position_without_field_dependencies():
    ports = [
        uport("ITEM_A", "FROM_WIDGETS", "string", 20),
        uport("AMOUNT_A", "FROM_WIDGETS", "decimal", 10),
    ]
    xml = two_source_union((), ports, {"WIDGET_ID": "ITEM_A", "QTY": "AMOUNT_A"})
    result = convert_xml(xml)
    query = run_model(result.models[0].sql, TWO_TABLES)
    assert query.rows == sorted_rows(WIDGET_ITEMS + GADGET_ROWS)
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_union_output_takes_the_output_port_names():
    ports = [
        uport("AMOUNT_A", "FROM_WIDGETS", "decimal", 10),
        uport("ITEM_A", "FROM_WIDGETS", "string", 20),
    ]
    xml = two_source_union(ALL_DEPS, ports, {"WIDGET_ID": "ITEM_A", "QTY": "AMOUNT_A"})
    query = run_model(convert_xml(xml).models[0].sql, TWO_TABLES, cte="un_items")
    assert sorted(query.columns) == ["amount", "item_id"]


def test_union_conversion_is_deterministic():
    xml = union_of_router_groups()
    assert convert_xml(xml).models[0].sql == convert_xml(xml).models[0].sql
