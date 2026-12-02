"""Conversion issues and the conversion report (markdown and JSON)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .convert import ConversionResult

INFO = "info"
WARNING = "warning"
ERROR = "error"
LEVELS = (ERROR, WARNING, INFO)


@dataclass
class Issue:
    """Something the converter could not translate faithfully, or wants a human to look at."""

    level: str
    code: str
    mapping: str = ""
    transformation: str = ""
    port: str = ""
    message: str = ""
    model: str = ""


def count_by_level(issues: list[Issue]) -> dict[str, int]:
    return {level: sum(1 for i in issues if i.level == level) for level in LEVELS}


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == ERROR for i in issues)


def render_json(result: ConversionResult) -> str:
    payload = {
        "summary": {"models": len(result.models), **count_by_level(result.issues)},
        "models": [
            {
                "name": m.name,
                "mapping": m.mapping,
                "transformations": m.transformations,
                "refs": m.refs,
                "sources": [f"{s}.{t}" for s, t in m.sources],
                "issues": [asdict(i) for i in result.issues if i.model == m.name],
            }
            for m in result.models
        ],
        "other_issues": [asdict(i) for i in result.issues if not i.model],
    }
    return json.dumps(payload, indent=2) + "\n"


def render_markdown(result: ConversionResult) -> str:
    counts = count_by_level(result.issues)
    lines = [
        "# Conversion report",
        "",
        f"- Models: {len(result.models)}",
        f"- Errors: {counts[ERROR]}",
        f"- Warnings: {counts[WARNING]}",
        f"- Info: {counts[INFO]}",
        "",
    ]
    for m in result.models:
        lines += [f"## {m.name}", "", f"Mapping: `{m.mapping}`", ""]
        lines += ["Transformations converted:", ""]
        lines += [f"- {t}" for t in m.transformations] or ["- (none)"]
        lines.append("")
        lines += _issue_table([i for i in result.issues if i.model == m.name])
    other = [i for i in result.issues if not i.model]
    if other:
        lines += ["## Other issues", ""] + _issue_table(other)
    return "\n".join(lines).rstrip("\n") + "\n"


def _issue_table(issues: list[Issue]) -> list[str]:
    if not issues:
        return ["No issues.", ""]
    rows = ["| Level | Code | Transformation | Port | Message |", "|---|---|---|---|---|"]
    for i in issues:
        message = i.message.replace("|", "\\|").replace("\n", " ")
        rows.append(f"| {i.level} | {i.code} | {i.transformation} | {i.port} | {message} |")
    return rows + [""]
