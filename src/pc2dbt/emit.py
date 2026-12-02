"""Write the dbt project: models, sources.yml, schema.yml, project files and the report."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .convert import ConversionResult
from .report import render_json, render_markdown


def write_project(
    result: ConversionResult, out_dir: str | Path, project_name: str = "pc2dbt_output"
) -> None:
    out = Path(out_dir)
    models_dir = out / "models"
    for model in result.models:
        _write(models_dir / _directory_name(model.mapping) / f"{model.name}.sql", model.sql)
    _write(models_dir / "sources.yml", sources_yml(result))
    _write(models_dir / "schema.yml", schema_yml(result))
    _write(out / "dbt_project.yml", project_yml(result, project_name))
    _write(out / "profiles.yml", profiles_yml(project_name))
    _write(out / "conversion_report.md", render_markdown(result))
    _write(out / "conversion_report.json", render_json(result))


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _directory_name(mapping_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", mapping_name) or "mapping"


def _quoted(value: str) -> str:
    """A JSON string is also a valid double-quoted YAML scalar."""
    return json.dumps(value, ensure_ascii=False)


def project_yml(result: ConversionResult, project_name: str) -> str:
    lines = [
        f"name: {_quoted(project_name)}",
        'version: "1.0.0"',
        "config-version: 2",
        f"profile: {_quoted(project_name)}",
        'model-paths: ["models"]',
    ]
    if result.variables:
        lines.append("vars:")
        lines += [f"  {name}: {_quoted(value)}" for name, value in sorted(result.variables.items())]
    return "\n".join(lines) + "\n"


def profiles_yml(project_name: str) -> str:
    lines = [
        f"{project_name}:",
        "  target: dev",
        "  outputs:",
        "    dev:",
        "      type: duckdb",
        f"      path: {_quoted(project_name + '.duckdb')}",
        "      threads: 1",
    ]
    return "\n".join(lines) + "\n"


def sources_yml(result: ConversionResult) -> str:
    """One source per owner, listing only the tables the models read."""
    lines = ["version: 2", ""]
    by_source: dict[str, list] = {}
    for table in result.sources:
        by_source.setdefault(table.source, []).append(table)
    if not by_source:
        return "version: 2\n\nsources: []\n"
    lines.append("sources:")
    for source in sorted(by_source):
        lines += [f"  - name: {source}", "    tables:"]
        for table in sorted(by_source[source], key=lambda t: t.name):
            lines.append(f"      - name: {table.name}")
            if table.columns:
                lines.append("        columns:")
                lines += [f"          - name: {_quoted(column)}" for column in table.columns]
    return "\n".join(lines) + "\n"


def schema_yml(result: ConversionResult) -> str:
    if not result.models:
        return "version: 2\n\nmodels: []\n"
    lines = ["version: 2", "", "models:"]
    for model in result.models:
        lines.append(f"  - name: {model.name}")
        lines.append(f"    description: {_quoted('Converted from mapping ' + model.mapping)}")
        if model.columns:
            lines.append("    columns:")
        for column in model.columns:
            lines.append(f"      - name: {_quoted(column)}")
            if column in model.not_null:
                lines += ["        data_tests:", "          - not_null"]
    return "\n".join(lines) + "\n"
