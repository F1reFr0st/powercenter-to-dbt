"""Test helpers: builders for synthetic PowerCenter export XML and a DuckDB runner.

The XML structure (tags, attribute names, the ``NAME ="x"`` spacing) is copied from a real
PowerCenter repository export. All object names are synthetic and unrelated to the sample.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

import duckdb

# --------------------------------------------------------------------------------------
# XML primitives
# --------------------------------------------------------------------------------------


def _esc(value: Any) -> str:
    text = str(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = text.replace('"', "&quot;").replace("'", "&apos;")
    return text.replace("\r", "&#xD;").replace("\n", "&#xA;")


def _attrs(**values: Any) -> str:
    return "".join(f' {key} ="{_esc(val)}"' for key, val in values.items() if val is not None)


# --------------------------------------------------------------------------------------
# Sources and targets
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Col:
    name: str
    datatype: str = "varchar2"
    precision: int = 50
    scale: int = 0
    nullable: bool = True
    key: str = "NOT A KEY"


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Col, ...]
    owner: str | None = "LANDING"
    dbd: str | None = "DBD_Landing"


def source_xml(table: Table, dbtype: str = "Oracle") -> str:
    head = _attrs(
        BUSINESSNAME="",
        DATABASETYPE=dbtype,
        DBDNAME=table.dbd,
        DESCRIPTION="",
        NAME=table.name,
        OBJECTVERSION="1",
        OWNERNAME=table.owner,
        VERSIONNUMBER="1",
    )
    fields = []
    for number, col in enumerate(table.columns, start=1):
        fields.append(
            "<SOURCEFIELD"
            + _attrs(
                BUSINESSNAME="",
                DATATYPE=col.datatype,
                DESCRIPTION="",
                FIELDNUMBER=number,
                FIELDPROPERTY="0",
                FIELDTYPE="ELEMITEM",
                HIDDEN="NO",
                KEYTYPE=col.key,
                LENGTH="0",
                LEVEL="0",
                NAME=col.name,
                NULLABLE="NULL" if col.nullable else "NOTNULL",
                OCCURS="0",
                OFFSET="0",
                PHYSICALLENGTH=col.precision,
                PHYSICALOFFSET="0",
                PICTURETEXT="",
                PRECISION=col.precision,
                SCALE=col.scale,
                USAGE_FLAGS="",
            )
            + "/>"
        )
    return f"<SOURCE{head}>\n" + "\n".join(fields) + "\n</SOURCE>"


def target_xml(table: Table, dbtype: str = "Oracle") -> str:
    head = _attrs(
        BUSINESSNAME="",
        CONSTRAINT="",
        DATABASETYPE=dbtype,
        DESCRIPTION="",
        NAME=table.name,
        OBJECTVERSION="1",
        TABLEOPTIONS="",
        VERSIONNUMBER="1",
    )
    fields = []
    for number, col in enumerate(table.columns, start=1):
        fields.append(
            "<TARGETFIELD"
            + _attrs(
                BUSINESSNAME="",
                DATATYPE=col.datatype,
                DESCRIPTION="",
                FIELDNUMBER=number,
                KEYTYPE=col.key,
                NAME=col.name,
                NULLABLE="NULL" if col.nullable else "NOTNULL",
                PICTURETEXT="",
                PRECISION=col.precision,
                SCALE=col.scale,
            )
            + "/>"
        )
    return f"<TARGET{head}>\n" + "\n".join(fields) + "\n</TARGET>"


# --------------------------------------------------------------------------------------
# Transformations
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class P:
    """One TRANSFORMFIELD."""

    name: str
    datatype: str = "string"
    precision: int = 50
    scale: int = 0
    porttype: str = "INPUT/OUTPUT"
    expression: str | None = None
    expression_type: str | None = None
    group: str | None = None
    ref_field: str | None = None
    sort_key: bool | None = None
    sort_direction: str | None = None
    default: str = ""

    def xml(self) -> str:
        expression_type = self.expression_type
        if expression_type is None and self.expression is not None:
            expression_type = "GENERAL"
        sort_direction = self.sort_direction
        if self.sort_key is not None and sort_direction is None:
            sort_direction = "ASCENDING"
        return (
            "<TRANSFORMFIELD"
            + _attrs(
                DATATYPE=self.datatype,
                DEFAULTVALUE=self.default,
                DESCRIPTION="",
                EXPRESSION=self.expression,
                EXPRESSIONTYPE=expression_type,
                GROUP=self.group,
                ISSORTKEY=None if self.sort_key is None else ("YES" if self.sort_key else "NO"),
                NAME=self.name,
                # only Union output ports carry OUTPUTGROUP in a real export
                OUTPUTGROUP=self.group if self.group and self.group == "OUTPUT" else None,
                PICTURETEXT="",
                PORTTYPE=self.porttype,
                PRECISION=self.precision,
                REF_FIELD=self.ref_field,
                SCALE=self.scale,
                SORTDIRECTION=sort_direction,
            )
            + "/>"
        )


def io(name: str, datatype: str = "string", precision: int = 50, scale: int = 0, **kw: Any) -> P:
    return P(name, datatype, precision, scale, "INPUT/OUTPUT", **kw)


def inp(name: str, datatype: str = "string", precision: int = 50, scale: int = 0, **kw: Any) -> P:
    return P(name, datatype, precision, scale, "INPUT", **kw)


def out(
    name: str, expression: str, datatype: str = "string", precision: int = 50, scale: int = 0
) -> P:
    return P(name, datatype, precision, scale, "OUTPUT", expression=expression, default="NULL")


def var(
    name: str, expression: str, datatype: str = "decimal", precision: int = 18, scale: int = 4
) -> P:
    return P(name, datatype, precision, scale, "LOCAL VARIABLE", expression=expression)


def passthru(
    name: str, datatype: str = "string", precision: int = 50, scale: int = 0, **kw: Any
) -> P:
    """INPUT/OUTPUT port of an Expression as a real export writes it: EXPRESSION = own name."""
    return P(name, datatype, precision, scale, "INPUT/OUTPUT", expression=name, **kw)


def group_by(name: str, datatype: str = "string", precision: int = 50, scale: int = 0) -> P:
    """Aggregator group-by port: INPUT/OUTPUT, EXPRESSION = own name, EXPRESSIONTYPE GROUPBY."""
    return P(
        name,
        datatype,
        precision,
        scale,
        "INPUT/OUTPUT",
        expression=name,
        expression_type="GROUPBY",
    )


def agg(
    name: str, expression: str, datatype: str = "decimal", precision: int = 18, scale: int = 4
) -> P:
    """Aggregator output port, with the default value a real export carries."""
    return P(
        name,
        datatype,
        precision,
        scale,
        "OUTPUT",
        expression=expression,
        default="ERROR('transformation error')",
    )


def master(name: str, datatype: str = "string", precision: int = 50, scale: int = 0) -> P:
    return P(name, datatype, precision, scale, "INPUT/OUTPUT/MASTER")


def group_xml(name: str, type_: str, order: int, expression: str | None = None) -> str:
    return (
        "<GROUP"
        + _attrs(DESCRIPTION="", EXPRESSION=expression, NAME=name, ORDER=order, TYPE=type_)
        + "/>"
    )


@dataclass(frozen=True)
class T:
    """One TRANSFORMATION element."""

    name: str
    type: str  # the TYPE attribute as exported ("Custom Transformation" for a Union)
    ports: tuple[P, ...] = ()
    attributes: Mapping[str, str] = field(default_factory=dict)
    groups: tuple[str, ...] = ()  # already rendered GROUP elements
    field_deps: tuple[tuple[str, str], ...] = ()
    template: str | None = None
    extra: str = ""  # raw XML appended inside the element (for tolerance tests)

    def xml(self) -> str:
        head = _attrs(
            COMPONENTVERSION="1000000" if self.template else None,
            DESCRIPTION="",
            NAME=self.name,
            OBJECTVERSION="1",
            REUSABLE="NO",
            TEMPLATEID="303001" if self.template else None,
            TEMPLATENAME=self.template,
            TYPE=self.type,
            VERSIONNUMBER="1",
        )
        lines = list(self.groups)
        lines += [port.xml() for port in self.ports]
        lines += [
            "<TABLEATTRIBUTE" + _attrs(NAME=name, VALUE=value) + "/>"
            for name, value in self.attributes.items()
        ]
        lines += [
            "<FIELDDEPENDENCY" + _attrs(INPUTFIELD=src, OUTPUTFIELD=dst) + "/>"
            for src, dst in self.field_deps
        ]
        if self.extra:
            lines.append(self.extra)
        return f"<TRANSFORMATION{head}>\n" + "\n".join(lines) + "\n</TRANSFORMATION>"


def transformation(
    name: str,
    type_: str,
    ports: Iterable[P],
    attributes: Mapping[str, str] | None = None,
    **kw: Any,
) -> T:
    return T(name, type_, tuple(ports), dict(attributes or {}), **kw)


_SQ_DATATYPES = {
    "varchar2": "string",
    "varchar": "string",
    "char": "string",
    "number": "decimal",
    "number(p,s)": "decimal",
    "date": "date/time",
    "timestamp": "date/time",
}

_SQ_DEFAULT_ATTRIBUTES = {
    "Sql Query": "",
    "User Defined Join": "",
    "Source Filter": "",
    "Number Of Sorted Ports": "0",
    "Tracing Level": "Normal",
    "Select Distinct": "NO",
    "Is Partitionable": "NO",
    "Pre SQL": "",
    "Post SQL": "",
    "Output is deterministic": "NO",
    "Output is repeatable": "Never",
}


def source_qualifier(
    table: Table, name: str | None = None, attributes: Mapping[str, str] | None = None
) -> T:
    """A Source Qualifier with one INPUT/OUTPUT port per source column (same names)."""
    ports = [
        io(c.name, _SQ_DATATYPES.get(c.datatype, c.datatype), c.precision, c.scale)
        for c in table.columns
    ]
    merged = {**_SQ_DEFAULT_ATTRIBUTES, **(attributes or {})}
    return transformation(name or f"SQ_{table.name}", "Source Qualifier", ports, merged)


# --------------------------------------------------------------------------------------
# Mapping and folder
# --------------------------------------------------------------------------------------

Links = Sequence[str] | Mapping[str, str] | Sequence[tuple[str, str]]


class MappingBuilder:
    """Collects the children of one MAPPING element in the order a real export uses."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._transformations: list[str] = []
        self._instances: list[str] = []
        self._connectors: list[str] = []
        self._variables: list[str] = []
        self._targets: list[str] = []
        self._types: dict[str, str] = {}
        self.extra = ""

    def add(
        self, t: T, instance: str | None = None, associated: Sequence[str] = ()
    ) -> MappingBuilder:
        """Add a transformation and one instance of it (instance name defaults to its name)."""
        self._transformations.append(t.xml())
        self.instance(instance or t.name, t.name, t.type, associated)
        return self

    def instance(
        self, name: str, transformation_name: str, type_: str, associated: Sequence[str] = ()
    ) -> MappingBuilder:
        head = _attrs(
            DESCRIPTION="",
            NAME=name,
            REUSABLE="NO",
            TRANSFORMATION_NAME=transformation_name,
            TRANSFORMATION_TYPE=type_,
            TYPE="TRANSFORMATION",
        )
        if associated:
            body = "".join(f"<ASSOCIATED_SOURCE_INSTANCE{_attrs(NAME=a)}/>" for a in associated)
            self._instances.append(f"<INSTANCE{head}>{body}</INSTANCE>")
        else:
            self._instances.append(f"<INSTANCE{head}/>")
        self._types[name] = type_
        return self

    def source_instance(
        self, name: str, table: str | None = None, dbd: str | None = "DBD_Landing"
    ) -> MappingBuilder:
        head = _attrs(
            DBDNAME=dbd,
            DESCRIPTION="",
            NAME=name,
            TRANSFORMATION_NAME=table or name,
            TRANSFORMATION_TYPE="Source Definition",
            TYPE="SOURCE",
        )
        self._instances.append(f"<INSTANCE{head}/>")
        self._types[name] = "Source Definition"
        return self

    def target_instance(self, name: str, table: str | None = None) -> MappingBuilder:
        head = _attrs(
            DESCRIPTION="",
            NAME=name,
            TRANSFORMATION_NAME=table or name,
            TRANSFORMATION_TYPE="Target Definition",
            TYPE="TARGET",
        )
        pre_sql = "<TABLEATTRIBUTE" + _attrs(NAME="Pre SQL", VALUE=f"TRUNCATE TABLE {name}") + "/>"
        self._instances.append(f"<INSTANCE{head}>{pre_sql}</INSTANCE>")
        self._types[name] = "Target Definition"
        self._targets.append(name)
        return self

    def link(self, from_instance: str, to_instance: str, fields: Links) -> MappingBuilder:
        """Add connectors. ``fields``: names (same on both sides), {from: to}, or (from, to)."""
        if isinstance(fields, Mapping):
            pairs = list(fields.items())
        else:
            pairs = [(f, f) if isinstance(f, str) else tuple(f) for f in fields]
        for from_field, to_field in pairs:
            self._connectors.append(
                "<CONNECTOR"
                + _attrs(
                    FROMFIELD=from_field,
                    FROMINSTANCE=from_instance,
                    FROMINSTANCETYPE=self._types.get(from_instance, ""),
                    TOFIELD=to_field,
                    TOINSTANCE=to_instance,
                    TOINSTANCETYPE=self._types.get(to_instance, ""),
                )
                + "/>"
            )
        return self

    def variable(
        self,
        name: str,
        datatype: str,
        default: str,
        is_param: bool = True,
        precision: int = 29,
        scale: int = 9,
    ) -> MappingBuilder:
        self._variables.append(
            "<MAPPINGVARIABLE"
            + _attrs(
                DATATYPE=datatype,
                DEFAULTVALUE=default,
                DESCRIPTION="",
                ISEXPRESSIONVARIABLE="NO",
                ISPARAM="YES" if is_param else "NO",
                NAME=name,
                PRECISION=precision,
                SCALE=scale,
                USERDEFINED="YES",
            )
            + "/>"
        )
        return self

    def source(
        self,
        table: Table,
        instance: str | None = None,
        sq_name: str | None = None,
        attributes: Mapping[str, str] | None = None,
    ) -> str:
        """Add a source instance with its Source Qualifier, fully linked. Returns the SQ name."""
        src_inst = instance or table.name
        self.source_instance(src_inst, table.name, table.dbd)
        sq = source_qualifier(table, name=sq_name, attributes=attributes)
        self.add(sq, associated=[src_inst])
        self.link(src_inst, sq.name, [c.name for c in table.columns])
        return sq.name

    def step(
        self,
        t: T,
        from_instance: str,
        inputs: Mapping[str, str | None] | None = None,
        instance: str | None = None,
    ) -> str:
        """Add ``t`` and feed every input port from ``from_instance``. Returns the instance name.

        ``inputs`` maps input port -> upstream field (default: same name; ``None``: unconnected).
        """
        inst = instance or t.name
        self.add(t, instance=inst)
        for port in t.ports:
            if "INPUT" not in port.porttype:
                continue
            upstream = (inputs or {}).get(port.name, port.name)
            if upstream is not None:
                self.link(from_instance, inst, [(upstream, port.name)])
        return inst

    def target(
        self,
        table: Table,
        from_instance: str,
        links: Mapping[str, str | None] | None = None,
        instance: str | None = None,
    ) -> str:
        """Add a target instance fed from ``from_instance``.

        ``links`` maps target column -> upstream field (default: same names).
        """
        inst = instance or table.name
        self.target_instance(inst, table.name)
        mapping = links if links is not None else {c.name: c.name for c in table.columns}
        for to_field, from_field in mapping.items():
            if from_field is not None:
                self.link(from_instance, inst, [(from_field, to_field)])
        return inst

    def xml(self) -> str:
        head = _attrs(
            DESCRIPTION="", ISVALID="YES", NAME=self.name, OBJECTVERSION="1", VERSIONNUMBER="1"
        )
        load_order = [
            "<TARGETLOADORDER" + _attrs(ORDER=i, TARGETINSTANCE=t) + "/>"
            for i, t in enumerate(self._targets, start=1)
        ]
        parts = (
            self._transformations
            + self._instances
            + self._connectors
            + load_order
            + self._variables
            + ([self.extra] if self.extra else [])
            + ["<ERPINFO/>"]
        )
        return f"<MAPPING{head}>\n" + "\n".join(parts) + "\n</MAPPING>"


def folder_xml(
    sources: Iterable[Table] = (),
    targets: Iterable[Table] = (),
    mappings: Iterable[MappingBuilder | str] = (),
    name: str = "FLD_SYNTH",
    dbtype: str = "Oracle",
    extra: str = "",
) -> str:
    """A complete export document, with the same header a real export has."""
    body = [source_xml(s, dbtype) for s in sources]
    body += [target_xml(t, dbtype) for t in targets]
    body += [m if isinstance(m, str) else m.xml() for m in mappings]
    if extra:
        body.append(extra)
    folder_head = _attrs(
        NAME=name, GROUP="", OWNER="DEV_Synth", SHARED="NOTSHARED", DESCRIPTION="", UUID="0000"
    )
    return (
        '<?xml version="1.0" encoding="Windows-1252"?>\n'
        '<!DOCTYPE POWERMART SYSTEM "powrmart.dtd">\n'
        '<POWERMART CREATION_DATE="01/01/2024 00:00:00" REPOSITORY_VERSION="187.96">\n'
        f'<REPOSITORY NAME="REPO_Synth" VERSION="187" CODEPAGE="MS1252" DATABASETYPE="{dbtype}">\n'
        f"<FOLDER{folder_head}>\n" + "\n".join(body) + "\n</FOLDER>\n</REPOSITORY>\n</POWERMART>\n"
    )


# --------------------------------------------------------------------------------------
# A ready-made linear pipeline: source -> SQ -> step... -> target
# --------------------------------------------------------------------------------------

WIDGETS = Table(
    "SRC_WIDGETS",
    (
        Col("WIDGET_ID", "varchar2", 20, nullable=False, key="PRIMARY KEY"),
        Col("LABEL", "varchar2", 50),
        Col("QTY", "number", 10, 0),
        Col("UNIT_PRICE", "number(p,s)", 12, 2),
        Col("MADE_ON", "date", 19),
    ),
)
WIDGETS_DDL = (
    "widget_id varchar, label varchar, qty integer, unit_price decimal(12,2), made_on timestamp"
)
WIDGET_ROWS = [
    ("W1", "bolt", 5, Decimal("2.50"), datetime(2024, 3, 5, 14, 30)),
    ("W2", "nut", None, Decimal("1.00"), datetime(2024, 3, 6)),
    ("W3", None, 2, None, None),
    ("W4", "gear", 0, Decimal("10.00"), datetime(2023, 12, 31, 23, 59, 59)),
]
WIDGET_TABLES = {"landing.src_widgets": (WIDGETS_DDL, WIDGET_ROWS)}

# Target with the same column names as the source: the default end of a linear pipeline.
WIDGET_COPY = Table(
    "TGT_WIDGET_COPY",
    (
        Col("WIDGET_ID", "varchar2", 20),
        Col("LABEL", "varchar2", 50),
        Col("QTY", "number(p,s)", 10, 0),
        Col("UNIT_PRICE", "number(p,s)", 12, 2),
        Col("MADE_ON", "date", 19),
    ),
    owner=None,
    dbd=None,
)

# Ports matching WIDGETS, for pass-through style transformations.
WIDGET_PORTS = (
    io("WIDGET_ID", "string", 20),
    io("LABEL", "string", 50),
    io("QTY", "decimal", 10, 0),
    io("UNIT_PRICE", "decimal", 12, 2),
    io("MADE_ON", "date/time", 29, 9),
)


@dataclass(frozen=True)
class Step:
    """One transformation in a linear pipeline.

    ``inputs`` maps an input port to the upstream field feeding it. Ports missing from the
    mapping are fed by the upstream field of the same name; a value of ``None`` leaves the
    port unconnected.
    """

    transformation: T
    inputs: Mapping[str, str | None] = field(default_factory=dict)
    instance: str | None = None


def linear_folder(
    steps: Sequence[Step | T] = (),
    *,
    source: Table = WIDGETS,
    sq_attributes: Mapping[str, str] | None = None,
    sq_extra_associated: Sequence[str] = (),
    target: Table = WIDGET_COPY,
    target_links: Mapping[str, str | None] | None = None,
    variables: Sequence[tuple[str, str, str]] = (),
    mapping_name: str = "m_SYNTH_WIDGETS",
    source_instance: str | None = None,
    target_instance: str | None = None,
    extra_sources: Sequence[Table] = (),
    extra_targets: Sequence[Table] = (),
) -> str:
    """Export XML for ``source -> SQ_<source> -> steps... -> target``.

    ``target_links`` maps target column -> upstream field (``None`` = unconnected); by default
    every target column is fed by the upstream field of the same name.
    ``variables`` are (name, datatype, default) mapping parameters.
    """
    mb = MappingBuilder(mapping_name)
    src_inst = source_instance or source.name
    mb.source_instance(src_inst, source.name, source.dbd)
    for other in sq_extra_associated:
        mb.source_instance(other, other)
    sq = source_qualifier(source, attributes=sq_attributes)
    mb.add(sq, associated=[src_inst, *sq_extra_associated])
    mb.link(src_inst, sq.name, [c.name for c in source.columns])
    previous = sq.name
    for item in steps:
        step = item if isinstance(item, Step) else Step(item)
        inst = step.instance or step.transformation.name
        mb.add(step.transformation, instance=inst)
        for port in step.transformation.ports:
            if "INPUT" not in port.porttype:
                continue
            upstream = step.inputs.get(port.name, port.name)
            if upstream is not None:
                mb.link(previous, inst, [(upstream, port.name)])
        previous = inst
    tgt_inst = target_instance or target.name
    mb.target_instance(tgt_inst, target.name)
    links = target_links if target_links is not None else {c.name: c.name for c in target.columns}
    for to_field, from_field in links.items():
        if from_field is not None:
            mb.link(previous, tgt_inst, [(from_field, to_field)])
    for name, datatype, default in variables:
        mb.variable(name, datatype, default)
    return folder_xml(
        sources=[source, *extra_sources],
        targets=[target, *extra_targets],
        mappings=[mb],
    )


# --------------------------------------------------------------------------------------
# Running generated SQL in DuckDB
# --------------------------------------------------------------------------------------

_CONFIG_RE = re.compile(r"\{\{\s*config\(.*?\)\s*\}\}", re.DOTALL)
_SOURCE_RE = re.compile(r"\{\{\s*source\(\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]\s*\)\s*\}\}")
_REF_RE = re.compile(r"\{\{\s*ref\(\s*['\"](\w+)['\"]\s*\)\s*\}\}")
_VAR_RE = re.compile(
    r"\{\{\s*var\(\s*['\"](\w+)['\"]\s*(?:,\s*(?:\"([^\"]*)\"|'([^']*)'))?\s*\)\s*\}\}"
)
_FINAL_SELECT_RE = re.compile(r"select\s+\*\s+from\s+final\s*;?\s*$", re.IGNORECASE)


def to_duckdb_sql(sql: str, variables: Mapping[str, str] | None = None) -> str:
    """Replace the dbt Jinja a generated model may contain with plain SQL.

    ``{{ config(...) }}`` is dropped, ``{{ source('a', 'b') }}`` becomes ``a.b`` (schema.table),
    ``{{ ref('x') }}`` becomes ``main.x`` and ``{{ var("n", "default") }}`` becomes the value
    from ``variables`` or else its default.
    """
    overrides = dict(variables or {})

    def _var(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in overrides:
            return overrides[name]
        default = match.group(2) if match.group(2) is not None else match.group(3)
        assert default is not None, f"var({name!r}) has no default and no override was given"
        return default

    out_sql = _CONFIG_RE.sub("", sql)
    out_sql = _SOURCE_RE.sub(lambda m: f"{m.group(1)}.{m.group(2)}", out_sql)
    out_sql = _REF_RE.sub(lambda m: f"main.{m.group(1)}", out_sql)
    out_sql = _VAR_RE.sub(_var, out_sql)
    assert "{{" not in out_sql and "{%" not in out_sql, f"unhandled Jinja in SQL:\n{out_sql}"
    return out_sql


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    types: list[str]
    rows: list[tuple]

    def column(self, name: str) -> list:
        index = self.columns.index(name)
        return [row[index] for row in self.rows]

    def type_of(self, name: str) -> str:
        return self.types[self.columns.index(name)]


def _sort_key(row: Sequence[Any]) -> tuple:
    key = []
    for value in row:
        if value is None:
            key.append((0, 0.0, ""))
        elif isinstance(value, bool | int | float | Decimal):
            key.append((1, float(value), ""))
        else:
            key.append((2, 0.0, str(value)))
    return tuple(key)


def sorted_rows(rows: Iterable[Sequence[Any]]) -> list[tuple]:
    """Rows in a stable order that works with NULLs and mixed numeric types."""
    return sorted((tuple(r) for r in rows), key=_sort_key)


def run_model(
    sql: str,
    tables: Mapping[str, tuple[str, Sequence[Sequence[Any]]]],
    variables: Mapping[str, str] | None = None,
    cte: str | None = None,
    select: str = "*",
) -> QueryResult:
    """Run generated model SQL in an in-memory DuckDB and return sorted rows.

    ``tables`` maps ``"schema.table"`` (or ``"table"`` for the main schema, where ``ref()``
    resolves) to ``(column DDL, rows)``. With ``cte`` the trailing ``select * from final`` is
    replaced by ``select <select> from <cte>`` to look at an intermediate CTE.
    """
    query = to_duckdb_sql(sql, variables).strip()
    if cte is not None or select != "*":
        assert _FINAL_SELECT_RE.search(query), (
            f"model does not end with select * from final:\n{sql}"
        )
        query = _FINAL_SELECT_RE.sub(f"select {select} from {cte or 'final'}", query)
    con = duckdb.connect(":memory:")
    try:
        for name, (ddl, rows) in tables.items():
            if "." in name:
                con.execute(f"create schema if not exists {name.split('.')[0]}")
            con.execute(f"create table {name} ({ddl})")
            if rows:
                width = len(rows[0])
                con.executemany(
                    f"insert into {name} values ({', '.join('?' * width)})", [list(r) for r in rows]
                )
        try:
            relation = con.sql(query)
            columns = list(relation.columns)
            types = [str(t) for t in relation.types]
            rows_out = relation.fetchall()
        except duckdb.Error as exc:  # show the SQL: that is what the reader needs
            raise AssertionError(f"DuckDB rejected the generated SQL: {exc}\n\n{query}") from exc
    finally:
        con.close()
    return QueryResult(columns, types, sorted_rows(rows_out))


def eval_sql(expression_sql: str, from_clause: str = "") -> Any:
    """Evaluate one rendered SQL expression in DuckDB and return the scalar."""
    query = f"select {expression_sql} {from_clause}"
    con = duckdb.connect(":memory:")
    try:
        return con.execute(query).fetchone()[0]
    except duckdb.Error as exc:
        raise AssertionError(f"DuckDB rejected the rendered expression: {exc}\n\n{query}") from exc
    finally:
        con.close()


# --------------------------------------------------------------------------------------
# Issues
# --------------------------------------------------------------------------------------


def issues_matching(
    issues: Iterable[Any],
    level: str | None = None,
    text: str | None = None,
    transformation: str | None = None,
    port: str | None = None,
    code: str | None = None,
) -> list[Any]:
    """Issues filtered by level, code, a substring of code+message, transformation and port.

    All comparisons are case-insensitive (the spec does not fix the case of names in issues).
    """

    def _same(actual: Any, wanted: str) -> bool:
        return str(actual or "").lower() == wanted.lower()

    found = []
    for issue in issues:
        if level is not None and issue.level != level:
            continue
        if code is not None and issue.code != code:
            continue
        haystack = f"{getattr(issue, 'code', '')} {getattr(issue, 'message', '')}".lower()
        if text is not None and text.lower() not in haystack:
            continue
        if transformation is not None and not _same(issue.transformation, transformation):
            continue
        if port is not None and not _same(issue.port, port):
            continue
        found.append(issue)
    return found


def codes(issues: Iterable[Any]) -> set[str]:
    return {issue.code for issue in issues}


def describe(issues: Iterable[Any]) -> str:
    """Readable dump of issues for assertion messages."""
    return "\n".join(
        f"[{i.level}] {getattr(i, 'code', '')} {getattr(i, 'transformation', '')}."
        f"{getattr(i, 'port', '')}: {getattr(i, 'message', '')}"
        for i in issues
    )
