"""XML parser (SPEC §2.2): synthetic export -> Folder."""

from __future__ import annotations

from pathlib import Path

import pytest

from helpers import (
    WIDGETS,
    Col,
    MappingBuilder,
    P,
    Table,
    folder_xml,
    group_xml,
    inp,
    io,
    out,
    source_qualifier,
    transformation,
    var,
)
from pc2dbt.parser import parse_file, parse_string

SAMPLE = Path(__file__).resolve().parents[1] / "input" / "FLOWLINE_DEMO_JAFFLESHOP.xml"

BINS = Table(
    "SRC_BINS",
    (Col("BIN_CODE", "varchar2", 10, nullable=False), Col("AISLE", "varchar2", 5)),
    owner="WAREHOUSE",
    dbd="DBD_Warehouse",
)
FACTS = Table(
    "TGT_WIDGET_FACTS",
    (
        Col("ITEM_KEY", "varchar2", 20, nullable=False, key="PRIMARY KEY"),
        Col("ITEM_TOTAL", "number(p,s)", 14, 2),
        Col("BUILT_AT", "date", 19),
    ),
    owner=None,
    dbd=None,
)
BIN_SUMMARY = Table("TGT_BIN_SUMMARY", (Col("BIN_CODE", "varchar2", 10),), owner=None, dbd=None)

EXP_CALC = transformation(
    "EXP_CALC",
    "Expression",
    [
        io("WIDGET_ID", "string", 20),
        inp("IN_QTY", "decimal", 10, 0),
        inp("UNIT_PRICE", "decimal", 12, 2),
        var("v_GROSS", "IN_QTY * UNIT_PRICE", "decimal", 14, 2),
        var("v_BAND", "IIF(v_GROSS > 10,\r\n    'big',\r\n    'small')", "string", 5, 0),
        out("GROSS", "v_GROSS", "decimal", 14, 2),
        out("BAND", "v_BAND", "string", 5),
    ],
    {"Tracing Level": "Normal"},
)
FIL_QTY = transformation(
    "FIL_QTY",
    "Filter",
    [io("WIDGET_ID", "string", 20), io("QTY", "decimal", 10, 0)],
    {"Filter Condition": "NOT ISNULL(QTY) AND QTY > 0", "Tracing Level": "Normal"},
)
SRT_WIDGETS = transformation(
    "SRT_WIDGETS",
    "Sorter",
    [
        io("LABEL", "string", 50, sort_key=True),
        io("WIDGET_ID", "string", 20, sort_key=False),
        io("QTY", "decimal", 10, 0, sort_key=True, sort_direction="DESCENDING"),
    ],
    {"Case Sensitive": "YES", "Distinct": "NO", "Null Treated Low": "YES"},
)
RTR_SIZE = transformation(
    "RTR_SIZE",
    "Router",
    [
        P("WIDGET_ID", "string", 20, 0, "INPUT", group="INPUT"),
        P("QTY", "decimal", 10, 0, "INPUT", group="INPUT"),
        P("WIDGET_ID1", "string", 20, 0, "OUTPUT", group="G_BIG", ref_field="WIDGET_ID"),
        P("QTY1", "decimal", 10, 0, "OUTPUT", group="G_BIG", ref_field="QTY"),
        P("WIDGET_ID2", "string", 20, 0, "OUTPUT", group="DEFAULT1", ref_field="WIDGET_ID"),
        P("QTY2", "decimal", 10, 0, "OUTPUT", group="DEFAULT1", ref_field="QTY"),
        P("WIDGET_ID3", "string", 20, 0, "OUTPUT", group="G_SMALL", ref_field="WIDGET_ID"),
        P("QTY3", "decimal", 10, 0, "OUTPUT", group="G_SMALL", ref_field="QTY"),
    ],
    {"Tracing Level": "Normal"},
    groups=(
        group_xml("INPUT", "INPUT", 1),
        group_xml("G_BIG", "OUTPUT", 2, "QTY >= 5\r\n"),
        group_xml("DEFAULT1", "OUTPUT/DEFAULT", 4),
        group_xml("G_SMALL", "OUTPUT", 3, "QTY < 5 AND LABEL != 'x'"),
    ),
)
UN_ALL = transformation(
    "UN_ALL",
    "Custom Transformation",
    [
        P("WIDGET_ID", "string", 20, 0, "OUTPUT", group="OUTPUT"),
        P("QTY", "decimal", 10, 0, "OUTPUT", group="OUTPUT"),
        P("WIDGET_ID1", "string", 20, 0, "INPUT", group="BIG"),
        P("QTY1", "decimal", 10, 0, "INPUT", group="BIG"),
        P("WIDGET_ID2", "string", 20, 0, "INPUT", group="SMALL"),
        P("QTY2", "decimal", 10, 0, "INPUT", group="SMALL"),
    ],
    {"Is Active": "YES", "Class Name": "pmuniontrans"},
    groups=(
        group_xml("OUTPUT", "OUTPUT", 1),
        group_xml("BIG", "INPUT", 2),
        group_xml("SMALL", "INPUT", 3),
    ),
    field_deps=(
        ("WIDGET_ID1", "WIDGET_ID"),
        ("WIDGET_ID2", "WIDGET_ID"),
        ("QTY1", "QTY"),
        ("QTY2", "QTY"),
    ),
    template="Union Transformation",
    extra='<INITPROP DESCRIPTION ="" NAME ="Constructor" USERDEFINED ="NO" VALUE =""/>',
)
JNR_BINS = transformation(
    "JNR_BINS",
    "Joiner",
    [
        io("WIDGET_ID", "string", 20),
        inp("LABEL", "string", 50),
        P("BIN_CODE", "string", 10, 0, "INPUT/OUTPUT/MASTER"),
        P("AISLE", "string", 5, 0, "INPUT/MASTER"),
    ],
    {"Join Condition": "BIN_CODE = LABEL", "Join Type": "Master Outer Join"},
)
LKP_ODD = transformation(
    "LKP_ODD",
    "Lookup Procedure",
    [io("BIN_CODE", "string", 10), P("FOUND", "string", 1, 0, "LOOKUP/OUTPUT")],
    {"Lookup table name": "SOME_TABLE"},
    extra='<METADATAEXTENSION NAME ="Whatever" VALUE ="1"/><SOMETHING_NEW><CHILD/></SOMETHING_NEW>',
)

JUNK = """
<CONFIG DESCRIPTION ="Default session configuration object" ISDEFAULT ="YES" NAME ="cfg" VERSIONNUMBER ="1">
    <ATTRIBUTE NAME ="Advanced" VALUE =""/>
</CONFIG>
<SESSION DESCRIPTION ="" ISVALID ="YES" MAPPINGNAME ="m_SYNTH_PARSE" NAME ="s_SYNTH_PARSE" REUSABLE ="YES">
    <SESSTRANSFORMATIONINST SINSTANCENAME ="EXP_CALC_A" TRANSFORMATIONNAME ="EXP_CALC_A" TRANSFORMATIONTYPE ="Expression"/>
</SESSION>
<WORKFLOW DESCRIPTION ="" NAME ="wf_SYNTH">
    <TASKINSTANCE NAME ="Start" TASKTYPE ="Start"/>
</WORKFLOW>
<NEVER_SEEN_BEFORE FOO ="bar"><TRANSFORMATION NAME ="NOT_REAL" TYPE ="Filter"/></NEVER_SEEN_BEFORE>
"""  # noqa: E501


def build_xml() -> str:
    mb = MappingBuilder("m_SYNTH_PARSE")
    mb.source_instance("SRC_WIDGETS1", "SRC_WIDGETS")
    mb.source_instance("SRC_BINS", dbd="DBD_Warehouse")
    mb.add(source_qualifier(WIDGETS), associated=["SRC_WIDGETS1"])
    mb.add(source_qualifier(BINS), associated=["SRC_BINS"])
    mb.add(EXP_CALC, instance="EXP_CALC_A")
    mb.add(FIL_QTY)
    mb.add(SRT_WIDGETS)
    mb.add(RTR_SIZE)
    mb.add(UN_ALL)
    mb.add(JNR_BINS)
    mb.add(LKP_ODD)
    mb.target_instance("TGT_WIDGET_FACTS1", "TGT_WIDGET_FACTS")
    mb.target_instance("TGT_BIN_SUMMARY")
    mb.link("SRC_WIDGETS1", "SQ_SRC_WIDGETS", ["WIDGET_ID", "LABEL", "QTY"])
    mb.link("SQ_SRC_WIDGETS", "EXP_CALC_A", {"WIDGET_ID": "WIDGET_ID", "QTY": "IN_QTY"})
    mb.link("EXP_CALC_A", "TGT_WIDGET_FACTS1", {"WIDGET_ID": "ITEM_KEY", "GROSS": "ITEM_TOTAL"})
    mb.variable("$$CUTOFF_DT", "date/time", "01/31/2024 00:00:00")
    mb.variable("$$LAST_SEEN", "string", "", is_param=False, precision=20, scale=0)
    other = MappingBuilder("m_SYNTH_OTHER")
    other.source_instance("SRC_BINS", dbd="DBD_Warehouse")
    other.add(source_qualifier(BINS), associated=["SRC_BINS"])
    other.target_instance("TGT_BIN_SUMMARY")
    other.link("SRC_BINS", "SQ_SRC_BINS", ["BIN_CODE", "AISLE"])
    other.link("SQ_SRC_BINS", "TGT_BIN_SUMMARY", ["BIN_CODE"])
    return folder_xml([WIDGETS, BINS], [FACTS, BIN_SUMMARY], [mb, other], extra=JUNK)


@pytest.fixture(scope="module")
def folder():
    return parse_string(build_xml())


@pytest.fixture(scope="module")
def mapping(folder):
    return folder.mappings["m_SYNTH_PARSE"]


def port_of(mapping, transformation_name: str, port_name: str):
    ports = mapping.transformations[transformation_name].ports
    matches = [p for p in ports if p.name == port_name]
    assert len(matches) == 1, [p.name for p in ports]
    return matches[0]


# --------------------------------------------------------------------------------------
# Folder, sources, targets
# --------------------------------------------------------------------------------------


def test_folder_header(folder):
    assert folder.name == "FLD_SYNTH"
    assert folder.database_type == "Oracle"


def test_sources_and_targets_are_keyed_by_name(folder):
    assert list(folder.sources) == ["SRC_WIDGETS", "SRC_BINS"]
    assert list(folder.targets) == ["TGT_WIDGET_FACTS", "TGT_BIN_SUMMARY"]
    assert folder.sources["SRC_WIDGETS"].name == "SRC_WIDGETS"
    assert folder.targets["TGT_BIN_SUMMARY"].name == "TGT_BIN_SUMMARY"


def test_source_owner(folder):
    assert folder.sources["SRC_WIDGETS"].owner == "LANDING"
    assert folder.sources["SRC_BINS"].owner == "WAREHOUSE"


def test_source_columns_in_order_with_types(folder):
    columns = folder.sources["SRC_WIDGETS"].columns
    assert [c.name for c in columns] == ["WIDGET_ID", "LABEL", "QTY", "UNIT_PRICE", "MADE_ON"]
    assert [c.datatype for c in columns] == [
        "varchar2",
        "varchar2",
        "number",
        "number(p,s)",
        "date",
    ]
    assert [int(c.precision) for c in columns] == [20, 50, 10, 12, 19]
    assert [int(c.scale) for c in columns] == [0, 0, 0, 2, 0]


def test_source_column_nullability_and_key(folder):
    by_name = {c.name: c for c in folder.sources["SRC_WIDGETS"].columns}
    assert not by_name["WIDGET_ID"].nullable
    assert by_name["LABEL"].nullable
    assert by_name["WIDGET_ID"].key_type == "PRIMARY KEY"
    assert by_name["LABEL"].key_type == "NOT A KEY"


def test_target_columns(folder):
    columns = folder.targets["TGT_WIDGET_FACTS"].columns
    assert [c.name for c in columns] == ["ITEM_KEY", "ITEM_TOTAL", "BUILT_AT"]
    assert [c.datatype for c in columns] == ["varchar2", "number(p,s)", "date"]
    assert (int(columns[1].precision), int(columns[1].scale)) == (14, 2)
    assert not columns[0].nullable
    assert columns[1].nullable
    assert columns[0].key_type == "PRIMARY KEY"


def test_mappings_are_keyed_by_name(folder):
    assert list(folder.mappings) == ["m_SYNTH_PARSE", "m_SYNTH_OTHER"]
    assert folder.mappings["m_SYNTH_OTHER"].name == "m_SYNTH_OTHER"
    assert set(folder.mappings["m_SYNTH_OTHER"].transformations) == {"SQ_SRC_BINS"}


# --------------------------------------------------------------------------------------
# Transformations and ports
# --------------------------------------------------------------------------------------


def test_transformations_are_keyed_by_name_with_their_type(mapping):
    types = {name: t.type for name, t in mapping.transformations.items()}
    assert types == {
        "SQ_SRC_WIDGETS": "Source Qualifier",
        "SQ_SRC_BINS": "Source Qualifier",
        "EXP_CALC": "Expression",
        "FIL_QTY": "Filter",
        "SRT_WIDGETS": "Sorter",
        "RTR_SIZE": "Router",
        "UN_ALL": "Union",  # Custom Transformation + TEMPLATENAME "Union Transformation"
        "JNR_BINS": "Joiner",
        "LKP_ODD": "Lookup Procedure",  # unknown types are kept raw
    }
    assert mapping.transformations["EXP_CALC"].name == "EXP_CALC"


def test_transformations_nested_in_unknown_tags_are_not_picked_up(mapping, folder):
    for m in folder.mappings.values():
        assert "NOT_REAL" not in m.transformations


def test_custom_transformation_without_union_template_keeps_its_raw_type():
    custom = transformation(
        "CT_OTHER", "Custom Transformation", [io("A")], template="Some Other Template"
    )
    mb = MappingBuilder("m_CUSTOM").add(custom)
    folder = parse_string(folder_xml(mappings=[mb]))
    assert folder.mappings["m_CUSTOM"].transformations["CT_OTHER"].type == "Custom Transformation"


def test_port_order_is_the_xml_order(mapping):
    names = [p.name for p in mapping.transformations["EXP_CALC"].ports]
    assert names == ["WIDGET_ID", "IN_QTY", "UNIT_PRICE", "v_GROSS", "v_BAND", "GROSS", "BAND"]


def test_port_order_is_not_sorted():
    ports = [io(n) for n in ["ZED", "ALPHA", "MIDDLE", "BETA"]]
    mb = MappingBuilder("m_ORDER").add(transformation("EXP_ORDER", "Expression", ports))
    folder = parse_string(folder_xml(mappings=[mb]))
    parsed = folder.mappings["m_ORDER"].transformations["EXP_ORDER"].ports
    assert [p.name for p in parsed] == ["ZED", "ALPHA", "MIDDLE", "BETA"]


def test_port_basic_fields(mapping):
    port = port_of(mapping, "EXP_CALC", "GROSS")
    assert port.datatype == "decimal"
    assert (int(port.precision), int(port.scale)) == (14, 2)
    assert port.port_type == "OUTPUT"
    assert port.expression == "v_GROSS"
    assert port.expression_type == "GENERAL"
    assert port.default_value == "NULL"


def test_port_expression_keeps_quotes_and_line_breaks(mapping):
    expression = port_of(mapping, "EXP_CALC", "v_BAND").expression
    # &apos; is unescaped, &#xD;&#xA; are real line breaks (whitespace for the expression parser)
    assert "'big'" in expression and "'small'" in expression
    assert expression.split() == ["IIF(v_GROSS", ">", "10,", "'big',", "'small')"]


def test_port_without_expression_has_none_or_empty(mapping):
    assert not port_of(mapping, "EXP_CALC", "IN_QTY").expression


PORT_FLAGS = [
    # transformation, port, is_input, is_output, is_variable, is_master
    ("EXP_CALC", "WIDGET_ID", True, True, False, False),  # INPUT/OUTPUT
    ("EXP_CALC", "IN_QTY", True, False, False, False),  # INPUT
    ("EXP_CALC", "GROSS", False, True, False, False),  # OUTPUT
    ("EXP_CALC", "v_GROSS", False, False, True, False),  # LOCAL VARIABLE
    ("JNR_BINS", "BIN_CODE", True, True, False, True),  # INPUT/OUTPUT/MASTER
    ("JNR_BINS", "AISLE", True, False, False, True),  # INPUT/MASTER
    ("JNR_BINS", "LABEL", True, False, False, False),  # detail side input
    ("RTR_SIZE", "QTY1", False, True, False, False),
]


@pytest.mark.parametrize(
    ("transformation_name", "port_name", "is_input", "is_output", "is_variable", "is_master"),
    PORT_FLAGS,
)
def test_port_helpers(
    mapping, transformation_name, port_name, is_input, is_output, is_variable, is_master
):
    port = port_of(mapping, transformation_name, port_name)
    # §2.1: the helpers are properties
    actual = (port.is_input, port.is_output, port.is_variable, port.is_master)
    assert actual == (is_input, is_output, is_variable, is_master)


def test_table_attributes(mapping):
    attributes = mapping.transformations["FIL_QTY"].attributes
    assert attributes["Filter Condition"] == "NOT ISNULL(QTY) AND QTY > 0"
    assert attributes["Tracing Level"] == "Normal"
    joiner = mapping.transformations["JNR_BINS"].attributes
    assert joiner["Join Condition"] == "BIN_CODE = LABEL"
    assert joiner["Join Type"] == "Master Outer Join"


def test_source_qualifier_attributes_include_empty_values(mapping):
    attributes = mapping.transformations["SQ_SRC_WIDGETS"].attributes
    assert attributes["Select Distinct"] == "NO"
    assert attributes["Sql Query"] == ""
    assert attributes["Source Filter"] == ""


def test_sort_keys(mapping):
    ports = {p.name: p for p in mapping.transformations["SRT_WIDGETS"].ports}
    assert [p.name for p in mapping.transformations["SRT_WIDGETS"].ports] == [
        "LABEL",
        "WIDGET_ID",
        "QTY",
    ]
    assert ports["LABEL"].is_sort_key is True
    assert ports["WIDGET_ID"].is_sort_key is False
    assert ports["QTY"].is_sort_key is True
    assert ports["LABEL"].sort_direction.upper().startswith("ASC")
    assert ports["QTY"].sort_direction.upper().startswith("DESC")
    assert mapping.transformations["SRT_WIDGETS"].attributes["Null Treated Low"] == "YES"


def test_ports_outside_a_sorter_are_not_sort_keys(mapping):
    assert not port_of(mapping, "EXP_CALC", "WIDGET_ID").is_sort_key


# --------------------------------------------------------------------------------------
# Groups, REF_FIELD, field dependencies
# --------------------------------------------------------------------------------------


def test_router_groups(mapping):
    groups = {g.name: g for g in mapping.transformations["RTR_SIZE"].groups}
    assert set(groups) == {"INPUT", "G_BIG", "DEFAULT1", "G_SMALL"}
    assert groups["INPUT"].type == "INPUT"
    assert groups["G_BIG"].type == "OUTPUT"
    assert groups["DEFAULT1"].type == "OUTPUT/DEFAULT"
    assert {name: int(g.order) for name, g in groups.items()} == {
        "INPUT": 1,
        "G_BIG": 2,
        "G_SMALL": 3,
        "DEFAULT1": 4,
    }


def test_router_group_expressions(mapping):
    groups = {g.name: g for g in mapping.transformations["RTR_SIZE"].groups}
    assert groups["G_BIG"].expression.strip() == "QTY >= 5"  # the export ends it with CR LF
    assert groups["G_SMALL"].expression == "QTY < 5 AND LABEL != 'x'"
    assert not groups["DEFAULT1"].expression
    assert not groups["INPUT"].expression


def test_router_ports_carry_group_and_ref_field(mapping):
    port = port_of(mapping, "RTR_SIZE", "QTY3")
    assert port.group == "G_SMALL"
    assert port.ref_field == "QTY"
    default_port = port_of(mapping, "RTR_SIZE", "WIDGET_ID2")
    assert (default_port.group, default_port.ref_field) == ("DEFAULT1", "WIDGET_ID")
    input_port = port_of(mapping, "RTR_SIZE", "QTY")
    assert input_port.group == "INPUT"
    assert not input_port.ref_field


def test_ports_without_group_or_ref_field(mapping):
    port = port_of(mapping, "EXP_CALC", "WIDGET_ID")
    assert not port.group
    assert not port.ref_field


def test_union_groups_and_field_dependencies(mapping):
    union = mapping.transformations["UN_ALL"]
    assert [(g.name, g.type, int(g.order)) for g in union.groups] == [
        ("OUTPUT", "OUTPUT", 1),
        ("BIG", "INPUT", 2),
        ("SMALL", "INPUT", 3),
    ]
    # (input field, output field), in XML order
    assert [tuple(d) for d in union.field_dependencies] == [
        ("WIDGET_ID1", "WIDGET_ID"),
        ("WIDGET_ID2", "WIDGET_ID"),
        ("QTY1", "QTY"),
        ("QTY2", "QTY"),
    ]
    assert port_of(mapping, "UN_ALL", "QTY2").group == "SMALL"
    assert port_of(mapping, "UN_ALL", "QTY").group == "OUTPUT"


def test_transformations_without_groups_or_dependencies_have_empty_lists(mapping):
    expression = mapping.transformations["EXP_CALC"]
    assert list(expression.groups) == []
    assert list(expression.field_dependencies) == []


# --------------------------------------------------------------------------------------
# Instances, connectors, variables
# --------------------------------------------------------------------------------------


def test_instances_are_keyed_by_instance_name(mapping):
    assert set(mapping.instances) == {
        "SRC_WIDGETS1",
        "SRC_BINS",
        "SQ_SRC_WIDGETS",
        "SQ_SRC_BINS",
        "EXP_CALC_A",
        "FIL_QTY",
        "SRT_WIDGETS",
        "RTR_SIZE",
        "UN_ALL",
        "JNR_BINS",
        "LKP_ODD",
        "TGT_WIDGET_FACTS1",
        "TGT_BIN_SUMMARY",
    }


@pytest.mark.parametrize(
    ("instance_name", "transformation_name", "kind"),
    [
        ("SRC_WIDGETS1", "SRC_WIDGETS", "SOURCE"),  # instance name != source name
        ("SRC_BINS", "SRC_BINS", "SOURCE"),
        ("TGT_WIDGET_FACTS1", "TGT_WIDGET_FACTS", "TARGET"),  # instance name != target name
        ("TGT_BIN_SUMMARY", "TGT_BIN_SUMMARY", "TARGET"),
        ("EXP_CALC_A", "EXP_CALC", "TRANSFORMATION"),  # instance name != transformation name
        ("FIL_QTY", "FIL_QTY", "TRANSFORMATION"),
    ],
)
def test_instance_resolves_through_transformation_name(
    mapping, instance_name, transformation_name, kind
):
    instance = mapping.instances[instance_name]
    assert instance.name == instance_name
    assert instance.transformation_name == transformation_name
    assert instance.kind == kind


def test_instance_transformation_type(mapping):
    assert mapping.instances["EXP_CALC_A"].transformation_type == "Expression"
    assert mapping.instances["SQ_SRC_WIDGETS"].transformation_type == "Source Qualifier"
    assert mapping.instances["SRC_WIDGETS1"].transformation_type == "Source Definition"
    assert mapping.instances["TGT_WIDGET_FACTS1"].transformation_type == "Target Definition"


def test_associated_sources(mapping):
    # the associated source is an *instance* name
    assert list(mapping.instances["SQ_SRC_WIDGETS"].associated_sources) == ["SRC_WIDGETS1"]
    assert list(mapping.instances["SQ_SRC_BINS"].associated_sources) == ["SRC_BINS"]
    assert list(mapping.instances["EXP_CALC_A"].associated_sources) == []


def test_several_associated_sources_are_all_kept():
    mb = MappingBuilder("m_MULTI")
    mb.source_instance("SRC_WIDGETS").source_instance("SRC_BINS")
    mb.add(source_qualifier(WIDGETS, name="SQ_BOTH"), associated=["SRC_WIDGETS", "SRC_BINS"])
    folder = parse_string(folder_xml([WIDGETS, BINS], [], [mb]))
    instance = folder.mappings["m_MULTI"].instances["SQ_BOTH"]
    assert list(instance.associated_sources) == ["SRC_WIDGETS", "SRC_BINS"]


def test_connectors_in_xml_order(mapping):
    connectors = [
        (c.from_instance, c.from_field, c.to_instance, c.to_field) for c in mapping.connectors
    ]
    assert connectors == [
        ("SRC_WIDGETS1", "WIDGET_ID", "SQ_SRC_WIDGETS", "WIDGET_ID"),
        ("SRC_WIDGETS1", "LABEL", "SQ_SRC_WIDGETS", "LABEL"),
        ("SRC_WIDGETS1", "QTY", "SQ_SRC_WIDGETS", "QTY"),
        ("SQ_SRC_WIDGETS", "WIDGET_ID", "EXP_CALC_A", "WIDGET_ID"),
        ("SQ_SRC_WIDGETS", "QTY", "EXP_CALC_A", "IN_QTY"),
        ("EXP_CALC_A", "WIDGET_ID", "TGT_WIDGET_FACTS1", "ITEM_KEY"),
        ("EXP_CALC_A", "GROSS", "TGT_WIDGET_FACTS1", "ITEM_TOTAL"),
    ]


def variable_named(mapping, bare_name: str):
    """§2.1: ``Mapping.variables`` keys and ``MappingVariable.name`` keep the ``$$`` prefix."""
    variable = mapping.variables[f"$${bare_name}"]
    assert variable.name == f"$${bare_name}"
    return variable


def test_mapping_variables(mapping):
    assert len(mapping.variables) == 2
    cutoff = variable_named(mapping, "CUTOFF_DT")
    assert cutoff.datatype == "date/time"
    assert cutoff.default_value == "01/31/2024 00:00:00"  # raw; normalising is convert()'s job
    assert cutoff.is_param is True
    last_seen = variable_named(mapping, "LAST_SEEN")
    assert last_seen.datatype == "string"
    assert not last_seen.default_value
    assert last_seen.is_param is False


def test_mapping_without_variables(folder):
    assert len(folder.mappings["m_SYNTH_OTHER"].variables) == 0


# --------------------------------------------------------------------------------------
# Tolerance
# --------------------------------------------------------------------------------------


def test_unknown_tags_and_attributes_are_ignored(mapping):
    # LKP_ODD carries METADATAEXTENSION and an unknown nested tag; UN_ALL carries INITPROP
    lookup = mapping.transformations["LKP_ODD"]
    assert [p.name for p in lookup.ports] == ["BIN_CODE", "FOUND"]
    assert lookup.attributes == {"Lookup table name": "SOME_TABLE"}
    assert port_of(mapping, "LKP_ODD", "FOUND").port_type == "LOOKUP/OUTPUT"
    assert len(mapping.transformations["UN_ALL"].ports) == 6


def test_empty_folder_parses():
    folder = parse_string(folder_xml())
    assert folder.name == "FLD_SYNTH"
    assert len(folder.sources) == 0
    assert len(folder.targets) == 0
    assert len(folder.mappings) == 0


def test_parse_is_repeatable():
    xml = build_xml()
    assert parse_string(xml) == parse_string(xml)


def test_parse_file_matches_parse_string(tmp_path):
    xml = build_xml()
    path = tmp_path / "export.xml"
    path.write_text(xml, encoding="cp1252")
    assert parse_file(path) == parse_string(xml)
    assert parse_file(str(path)) == parse_string(xml)


# --------------------------------------------------------------------------------------
# The real sample: counts only
# --------------------------------------------------------------------------------------


def test_parse_file_reads_the_real_sample():
    folder = parse_file(SAMPLE)
    assert len(folder.mappings) == 3
    assert len(folder.targets) == 16
    assert len(folder.sources) == 12
