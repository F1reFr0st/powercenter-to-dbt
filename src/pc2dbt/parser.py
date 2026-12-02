"""PowerCenter XML export -> `Folder`.

Tolerant by design: unknown tags and attributes are ignored and unknown transformation types are
kept with their raw type, so that the converter can report them instead of crashing here.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .model import (
    KIND_TRANSFORMATION,
    Column,
    Connector,
    Folder,
    Group,
    Instance,
    Mapping,
    MappingVariable,
    Port,
    Table,
    Transformation,
)

UNION_TEMPLATE = "Union Transformation"
UNION_TYPE = "Union"


def parse_file(path: str | Path) -> Folder:
    """Parse an export file. Bytes are handed to the XML parser so the declared encoding is used."""
    return _folder_from_root(ET.fromstring(Path(path).read_bytes()))


def parse_string(xml_text: str) -> Folder:
    return _folder_from_root(ET.fromstring(xml_text))


def _folder_from_root(root: ET.Element) -> Folder:
    folder_el = root if root.tag == "FOLDER" else root.find(".//FOLDER")
    repository = root if root.tag == "REPOSITORY" else root.find(".//REPOSITORY")
    scope = folder_el if folder_el is not None else root
    folder = Folder(name=scope.get("NAME", ""))
    if repository is not None:
        folder.database_type = repository.get("DATABASETYPE", "")
    for el in scope.iter("SOURCE"):
        table = _table(el, "SOURCEFIELD")
        folder.sources[table.name] = table
    for el in scope.iter("TARGET"):
        table = _table(el, "TARGETFIELD")
        folder.targets[table.name] = table
    for el in scope.iter("MAPPING"):
        mapping = _mapping(el)
        folder.mappings[mapping.name] = mapping
    if not folder.database_type:
        folder.database_type = next((el.get("DATABASETYPE", "") for el in scope.iter("SOURCE")), "")
    return folder


def _int(value: str | None) -> int:
    try:
        return int((value or "0").strip())
    except ValueError:
        return 0


def _table(el: ET.Element, field_tag: str) -> Table:
    columns = [
        Column(
            name=f.get("NAME", ""),
            datatype=f.get("DATATYPE", ""),
            precision=_int(f.get("PRECISION")),
            scale=_int(f.get("SCALE")),
            nullable=f.get("NULLABLE", "NULL").upper() != "NOTNULL",
            key_type=f.get("KEYTYPE", ""),
        )
        for f in el.findall(field_tag)
    ]
    return Table(
        name=el.get("NAME", ""),
        owner=el.get("OWNERNAME", ""),
        columns=columns,
        dbd_name=el.get("DBDNAME", ""),
    )


def _mapping(el: ET.Element) -> Mapping:
    mapping = Mapping(name=el.get("NAME", ""))
    for t in el.findall("TRANSFORMATION"):
        transformation = _transformation(t)
        mapping.transformations[transformation.name] = transformation
    for i in el.findall("INSTANCE"):
        instance = _instance(i, mapping)
        mapping.instances[instance.name] = instance
    for c in el.findall("CONNECTOR"):
        mapping.connectors.append(
            Connector(
                from_instance=c.get("FROMINSTANCE", ""),
                from_field=c.get("FROMFIELD", ""),
                to_instance=c.get("TOINSTANCE", ""),
                to_field=c.get("TOFIELD", ""),
            )
        )
    for v in el.findall("MAPPINGVARIABLE"):
        variable = MappingVariable(
            name=v.get("NAME", ""),
            datatype=v.get("DATATYPE", ""),
            default_value=v.get("DEFAULTVALUE", ""),
            is_param=v.get("ISPARAM", "NO").upper() == "YES",
        )
        mapping.variables[variable.name] = variable
    return mapping


def _transformation_type(el: ET.Element) -> str:
    raw = el.get("TYPE", "")
    if raw == "Custom Transformation" and el.get("TEMPLATENAME") == UNION_TEMPLATE:
        return UNION_TYPE
    return raw


def _transformation(el: ET.Element) -> Transformation:
    return Transformation(
        name=el.get("NAME", ""),
        type=_transformation_type(el),
        ports=[_port(f) for f in el.findall("TRANSFORMFIELD")],
        attributes={a.get("NAME", ""): a.get("VALUE", "") for a in el.findall("TABLEATTRIBUTE")},
        groups=[
            Group(
                name=g.get("NAME", ""),
                type=g.get("TYPE", ""),
                expression=g.get("EXPRESSION"),
                order=_int(g.get("ORDER")),
            )
            for g in el.findall("GROUP")
        ],
        field_dependencies=[
            (d.get("INPUTFIELD", ""), d.get("OUTPUTFIELD", ""))
            for d in el.findall("FIELDDEPENDENCY")
        ],
    )


def _port(el: ET.Element) -> Port:
    return Port(
        name=el.get("NAME", ""),
        datatype=el.get("DATATYPE", ""),
        precision=_int(el.get("PRECISION")),
        scale=_int(el.get("SCALE")),
        port_type=el.get("PORTTYPE", ""),
        expression=el.get("EXPRESSION"),
        expression_type=el.get("EXPRESSIONTYPE", ""),
        group=el.get("GROUP", ""),
        ref_field=el.get("REF_FIELD", ""),
        is_sort_key=el.get("ISSORTKEY", "NO").upper() == "YES",
        sort_direction=el.get("SORTDIRECTION", ""),
        default_value=el.get("DEFAULTVALUE", ""),
    )


def _instance(el: ET.Element, mapping: Mapping) -> Instance:
    """The instance type is taken from its transformation when known, so Union is normalised."""
    transformation = mapping.transformations.get(el.get("TRANSFORMATION_NAME", ""))
    kind = el.get("TYPE", KIND_TRANSFORMATION)
    raw_type = el.get("TRANSFORMATION_TYPE", "")
    use_normalised = transformation is not None and kind == KIND_TRANSFORMATION
    return Instance(
        name=el.get("NAME", ""),
        transformation_name=el.get("TRANSFORMATION_NAME", ""),
        transformation_type=transformation.type if use_normalised else raw_type,
        kind=kind,
        associated_sources=[a.get("NAME", "") for a in el.findall("ASSOCIATED_SOURCE_INSTANCE")],
    )
