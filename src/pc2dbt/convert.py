"""Folder -> dbt models: one model per target instance."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from .dialect import KIND_DATE, Dialect, DuckDBDialect, datatype_kind, normalise_date_default
from .graph import GraphNode, Link, MappingGraph, NodeId
from .lints import lint_node, lint_target
from .model import Folder, Instance, Mapping, Table
from .report import ERROR, WARNING, Issue
from .transforms import FINAL_CTE, BuildContext, Cte, build_final, build_node

CONFIG_HEADER = "{{ config(materialized='table') }}"
ONCE_PER_MODEL = {"DIVISION_BY_ZERO"}  # issue codes reported once per model, not per port


@dataclass
class SourceTable:
    source: str  # dbt source name (lower-case owner)
    name: str  # lower-case table name
    columns: list[str] = field(default_factory=list)


@dataclass
class DbtModel:
    name: str
    mapping: str
    sql: str
    refs: list[str] = field(default_factory=list)
    sources: list[tuple[str, str]] = field(default_factory=list)  # (source name, table name)
    columns: list[str] = field(default_factory=list)
    not_null: list[str] = field(default_factory=list)  # columns declared NOT NULL in the target
    transformations: list[str] = field(default_factory=list)  # "<instance> (<type>)"


@dataclass
class ConversionResult:
    models: list[DbtModel] = field(default_factory=list)
    sources: list[SourceTable] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)


def convert(folder: Folder, dialect: Dialect | None = None) -> ConversionResult:
    dialect = dialect or DuckDBDialect()
    result = ConversionResult()
    sources: dict[tuple[str, str], list[str]] = {}
    for mapping in folder.mappings.values():
        param_env, param_types = _mapping_params(mapping, dialect, result)
        graph = MappingGraph(mapping)
        for target in mapping.target_instances():
            ctx = BuildContext(folder, mapping, dialect, param_env, param_types)
            model = _convert_target(target, graph, ctx)
            model.name = _unique_model_name(model, target, result, ctx)
            _check_self_reference(model, target, ctx)
            result.models.append(model)
            result.issues += _model_issues(ctx.issues, model.name)
            for key, columns in ctx.sources.items():
                sources.setdefault(key, columns)
    result.sources = [SourceTable(s, t, cols) for (s, t), cols in sorted(sources.items())]
    _check_refs(result)
    return result


# --- one model ----------------------------------------------------------------------------------


def _convert_target(target: Instance, graph: MappingGraph, ctx: BuildContext) -> DbtModel:
    links, nodes = graph.lineage(target.name)
    ctes: list[Cte] = []
    transformations: list[str] = []
    table = ctx.folder.targets.get(target.transformation_name)
    if table is None:
        ctx.issue(ERROR, "TARGET_NOT_FOUND", "no target definition found", target.name)
    ctx.consumed = _consumed_columns(nodes, links, table, ctx)
    for node in nodes:
        lint_node(node, ctx)
        built = build_node(node, ctx)
        ctes += built
        ctx.ctes[node.id] = built[-1]
        label = f"{node.id.instance} ({node.type})"
        if label not in transformations:
            transformations.append(label)
    lint_target(target.name, table, links, ctx)
    final = build_final(target, table, links, ctx)
    _check_cte_names(ctes, target, ctx)
    return DbtModel(
        name=target.transformation_name.lower(),
        mapping=ctx.mapping.name,
        sql=assemble_sql(ctes + [final]),
        refs=list(ctx.refs),
        sources=list(ctx.sources),
        columns=list(final.columns or []),
        not_null=[c.name.lower() for c in (table.columns if table else []) if not c.nullable],
        transformations=transformations,
    )


def _consumed_columns(
    nodes: list[GraphNode], links: dict[str, Link], table: Table | None, ctx: BuildContext
) -> dict[NodeId, dict[str, str]]:
    """For every node: the columns its consumers read, with the SQL type of the reading port."""
    consumed: dict[NodeId, dict[str, str]] = {}

    def record(link: Link, datatype: str, precision: int, scale: int) -> None:
        type_name = ctx.dialect.map_datatype(datatype, precision, scale) or "varchar"
        consumed.setdefault(link.node, {}).setdefault(link.field.lower(), type_name)

    for node in nodes:
        for port_name, link in node.inputs.items():
            port = node.transformation.port(port_name) if node.transformation else None
            if port is None:
                record(link, "", 0, 0)
            else:
                record(link, port.datatype, port.precision, port.scale)
    for field_name, link in links.items():
        column = table.column(field_name) if table else None
        if column is None:
            record(link, "", 0, 0)
        else:
            record(link, column.datatype, column.precision, column.scale)
    return consumed


def assemble_sql(ctes: list[Cte]) -> str:
    blocks = []
    for cte in ctes:
        body = "\n".join(f"    {line}" for line in cte.body.split("\n"))
        blocks.append(f"{cte.name} as (\n{body}\n)")
    return f"{CONFIG_HEADER}\n\nwith " + ",\n\n".join(blocks) + f"\n\nselect * from {FINAL_CTE}\n"


def _check_cte_names(ctes: list[Cte], target: Instance, ctx: BuildContext) -> None:
    names = [cte.name for cte in ctes] + [FINAL_CTE]
    for name in sorted({n for n in names if names.count(n) > 1}):
        ctx.issue(
            ERROR,
            "IDENTIFIER_COLLISION",
            f"several CTEs are named {name!r} after lower-casing",
            target.name,
        )


def _unique_model_name(
    model: DbtModel, target: Instance, result: ConversionResult, ctx: BuildContext
) -> str:
    """Two target instances of the same table would give two models with one name."""
    taken = {m.name for m in result.models}
    if model.name not in taken:
        return model.name
    ctx.issue(
        ERROR,
        "DUPLICATE_MODEL",
        f"target table {target.transformation_name} is loaded more than once; "
        "the models were given distinct names and must be merged by hand",
        target.name,
    )
    candidate = f"{model.name}__{ctx.mapping.name.lower()}"
    if candidate in taken:
        candidate = f"{candidate}__{target.name.lower()}"
    return candidate


def _check_self_reference(model: DbtModel, target: Instance, ctx: BuildContext) -> None:
    if model.name in model.refs:
        ctx.issue(
            ERROR,
            "SELF_REFERENCE",
            "the model reads the table it loads; dbt cannot build a model that refs itself",
            target.name,
        )


def _model_issues(issues: list[Issue], model_name: str) -> list[Issue]:
    """Stamp the model name, drop exact duplicates, keep once-per-model codes only once."""
    kept: list[Issue] = []
    seen_codes: set[str] = set()
    for issue in issues:
        stamped = replace(issue, model=model_name)
        if stamped.code in ONCE_PER_MODEL:
            if stamped.code in seen_codes:
                continue
            seen_codes.add(stamped.code)
            stamped = replace(stamped, transformation="", port="")
        if stamped not in kept:
            kept.append(stamped)
    return kept


def _check_refs(result: ConversionResult) -> None:
    names = {m.name for m in result.models}
    for model in result.models:
        for ref in model.refs:
            if ref not in names:
                result.issues.append(
                    Issue(
                        level=WARNING,
                        code="REF_NOT_GENERATED",
                        mapping=model.mapping,
                        message=f"ref('{ref}') points to a model that was not generated",
                        model=model.name,
                    )
                )


# --- mapping parameters -------------------------------------------------------------------------


def _mapping_params(
    mapping: Mapping, dialect: Dialect, result: ConversionResult
) -> tuple[dict[str, str], dict[str, str]]:
    """'$$NAME' -> SQL and '$$NAME' -> datatype; also registers the dbt vars and their defaults."""
    env: dict[str, str] = {}
    types: dict[str, str] = {}

    def warn(code: str, message: str, name: str) -> None:
        result.issues.append(
            Issue(level=WARNING, code=code, mapping=mapping.name, port=name, message=message)
        )

    for variable in mapping.variables.values():
        var_name = variable.name.lstrip("$").lower()
        type_name = dialect.map_datatype(variable.datatype, 0, 0)
        if type_name is None:
            warn("UNKNOWN_DATATYPE", f"unknown datatype {variable.datatype!r}", variable.name)
            type_name = "varchar"
        if type_name.startswith("decimal"):  # precision of a parameter is not in the model
            type_name = "double"
        default = variable.default_value
        if datatype_kind(variable.datatype) == KIND_DATE:
            iso = normalise_date_default(default)
            if iso is None:
                warn("PARAM_DEFAULT_FORMAT", f"default {default!r} is not a date", variable.name)
            default = iso if iso is not None else default
        if result.variables.setdefault(var_name, default) != default:
            warn(
                "PARAM_DEFAULT_CONFLICT",
                f"another mapping gives var {var_name!r} a different default",
                variable.name,
            )
        env[variable.name] = dialect.param(var_name, default, type_name)
        types[variable.name] = variable.datatype
    return env, types
