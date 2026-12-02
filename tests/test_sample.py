"""The real sample export: conversion as a whole (SPEC §1 "Done means", §5, §6).

Nothing here hard-codes a name from the sample: the expected model names, the source tables
and their columns are read from the XML at test time.
"""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pytest

from helpers import codes, describe, issues_matching, to_duckdb_sql
from pc2dbt.convert import convert
from pc2dbt.emit import write_project
from pc2dbt.parser import parse_file

SAMPLE = Path(__file__).resolve().parents[1] / "input" / "FLOWLINE_DEMO_JAFFLESHOP.xml"
XML = SAMPLE.read_text(encoding="cp1252")

# DuckDB column types for the empty source tables (§3.2 mapping, precision ignored)
DUCKDB_TYPES = {
    "varchar2": "varchar",
    "varchar": "varchar",
    "char": "varchar",
    "nvarchar2": "varchar",
    "number": "double",
    "number(p,s)": "double",
    "decimal": "double",
    "integer": "integer",
    "bigint": "bigint",
    "double": "double",
    "float": "double",
    "date": "timestamp",
    "timestamp": "timestamp",
}


def xml_names(tag: str) -> list[str]:
    return re.findall(rf"<{tag}\s[^>]*?\bNAME\s*=\s*\"([^\"]+)\"", XML)


def xml_source_columns() -> dict[str, list[tuple[str, str]]]:
    """source table name (lower) -> [(column, PowerCenter datatype)], straight from the XML."""
    tables: dict[str, list[tuple[str, str]]] = {}
    pattern = r"<SOURCE\s[^>]*?\bNAME\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</SOURCE>"
    for name, body in re.findall(pattern, XML, re.S):
        fields = re.findall(r"<SOURCEFIELD\s([^>]*)/>", body)
        columns = []
        for attrs in fields:
            column = re.search(r"\bNAME\s*=\s*\"([^\"]+)\"", attrs).group(1)
            datatype = re.search(r"\bDATATYPE\s*=\s*\"([^\"]+)\"", attrs).group(1)
            columns.append((column.lower(), datatype))
        tables[name.lower()] = columns
    return tables


@pytest.fixture(scope="module")
def result():
    return convert(parse_file(SAMPLE))


def test_one_model_per_target_named_after_it(result):
    expected = sorted(name.lower() for name in xml_names("TARGET"))
    assert len(expected) == 16
    assert sorted(m.name for m in result.models) == expected


def test_every_model_belongs_to_a_mapping_of_the_export(result):
    mappings = set(xml_names("MAPPING"))
    assert len(mappings) == 3
    assert {m.mapping for m in result.models} == mappings


def test_no_error_level_issues(result):
    errors = issues_matching(result.issues, level="error")
    assert not errors, describe(errors)


def test_issue_levels_are_valid(result):
    assert {i.level for i in result.issues} <= {"info", "warning", "error"}
    assert all(i.code and i.message for i in result.issues)


def test_both_lints_fire_on_the_sample(result):
    # §5: variables assigned before they are read, and crossed connectors in the staging mapping
    assert issues_matching(result.issues, level="warning", code="VAR_ASSIGNED_BEFORE_READ")
    assert issues_matching(result.issues, level="warning", code="CROSSED_CONNECTORS")


def test_expected_informational_codes(result):
    # the sample divides, uses a two-digit year format and DATE_DIFF (§5)
    assert {"DIVISION_BY_ZERO", "TWO_DIGIT_YEAR", "DATE_DIFF_SEMANTICS"} <= codes(result.issues)


def test_issues_point_at_objects_of_the_export(result):
    mappings = set(xml_names("MAPPING"))
    instances = {n.upper() for n in xml_names("INSTANCE")}
    for issue in result.issues:
        assert issue.mapping in mappings, describe([issue])
        if issue.transformation:
            assert str(issue.transformation).upper() in instances, describe([issue])


def test_mapping_parameter_becomes_a_variable(result):
    declared = [n.lstrip("$").lower() for n in xml_names("MAPPINGVARIABLE")]
    assert sorted(result.variables) == sorted(declared)
    assert all(isinstance(v, str) for v in result.variables.values())


def test_every_model_has_the_documented_shape(result):
    for model in result.models:
        assert re.match(
            r"\s*\{\{\s*config\(\s*materialized\s*=\s*['\"]table['\"]\s*\)\s*\}\}", model.sql
        )
        assert re.search(r"select\s+\*\s+from\s+final\s*$", model.sql.strip()), model.name


def test_conversion_is_byte_identical_on_a_second_run(result):
    again = convert(parse_file(SAMPLE))
    assert [(m.name, m.mapping, m.sql) for m in again.models] == [
        (m.name, m.mapping, m.sql) for m in result.models
    ]
    assert describe(again.issues) == describe(result.issues)
    assert again.variables == result.variables


def tree(root: Path) -> dict[str, bytes]:
    files = sorted(p for p in root.rglob("*") if p.is_file())
    return {str(p.relative_to(root)): p.read_bytes() for p in files}


def test_written_project_is_byte_identical_on_a_second_run(tmp_path):
    write_project(convert(parse_file(SAMPLE)), tmp_path / "one")
    write_project(convert(parse_file(SAMPLE)), tmp_path / "two")
    first, second = tree(tmp_path / "one"), tree(tmp_path / "two")
    assert sorted(first) == sorted(second)
    assert first == second
    sql_files = [name for name in first if name.endswith(".sql")]
    assert len(sql_files) == 16


def build_all(result) -> dict[str, list[str]]:
    """Run every model in DuckDB, refs first, against empty source tables built from the XML
    source definitions. Returns model name -> column names of the table it produced."""
    source_columns = xml_source_columns()
    models = {m.name: m.sql for m in result.models}
    columns: dict[str, list[str]] = {}
    con = duckdb.connect(":memory:")
    try:
        used_sources = set()
        for sql in models.values():
            used_sources |= set(re.findall(r"source\(\s*'(\w+)'\s*,\s*'(\w+)'\s*\)", sql))
        assert used_sources, "no model reads a source"
        for schema, table in sorted(used_sources):
            assert table in source_columns, f"source {table} is not defined in the export"
            assert table not in models, f"{table} is a model and must be read with ref()"
            ddl = ", ".join(
                f'"{c}" {DUCKDB_TYPES.get(t, "varchar")}' for c, t in source_columns[table]
            )
            con.execute(f"create schema if not exists {schema}")
            con.execute(f"create table {schema}.{table} ({ddl})")

        refs = {n: set(re.findall(r"ref\(\s*'(\w+)'\s*\)", sql)) for n, sql in models.items()}
        for name, wanted in refs.items():
            assert wanted <= set(models), f"{name} refers to unknown models {wanted - set(models)}"
        assert any(refs.values()), "no model uses ref(): the marts read the staging targets"
        while len(columns) < len(models):
            ready = sorted(n for n in models if n not in columns and refs[n] <= set(columns))
            assert ready, f"ref() cycle among {sorted(set(models) - set(columns))}"
            for name in ready:
                query = to_duckdb_sql(models[name]).strip()
                try:
                    con.execute(f"create table main.{name} as {query}")
                except duckdb.Error as exc:
                    raise AssertionError(f"model {name} does not run: {exc}\n\n{query}") from exc
                described = con.execute(f"describe main.{name}").fetchall()
                columns[name] = [row[0] for row in described]
    finally:
        con.close()
    return columns


def test_every_model_runs_in_duckdb_in_dependency_order(result):
    assert len(build_all(result)) == 16


def test_model_columns_match_the_target_definition(result):
    """Column names and order of each model = its target's fields in the export."""
    targets = {}
    for name, body in re.findall(
        r"<TARGET\s[^>]*?\bNAME\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</TARGET>", XML, re.S
    ):
        fields = re.findall(r"<TARGETFIELD\s[^>]*?\bNAME\s*=\s*\"([^\"]+)\"", body)
        targets[name.lower()] = [f.lower() for f in fields]
    assert build_all(result) == targets
