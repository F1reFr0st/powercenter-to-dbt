"""One CTE builder per transformation type.

A builder receives a graph node (instance + output group, with its input links) and the build
context, and returns the CTEs it contributes; the last one is the node's own CTE. To support a
new transformation type, write one builder and register it in `BUILDERS`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from . import expr
from .dialect import Dialect
from .graph import (
    SIDE_DETAIL,
    SIDE_MASTER,
    GraphNode,
    Link,
    NodeId,
    Ordering,
    SortKey,
    propagate_ordering,
)
from .model import Folder, Instance, Mapping, Port, Table
from .report import ERROR, INFO, WARNING, Issue
from .variables import VariableResolver, lint_assigned_before_read

NULL = "null"
FINAL_CTE = "final"
DEFAULT_SOURCE_NAME = "raw"


@dataclass
class Cte:
    name: str
    body: str  # a select statement, not indented
    columns: list[str] | None = None  # lower-case output columns; None when unknown
    ordering: Ordering | None = None


@dataclass
class BuildContext:
    """Everything a builder needs, plus what the model collects while it is built."""

    folder: Folder
    mapping: Mapping
    dialect: Dialect
    param_env: dict[str, str] = field(default_factory=dict)  # '$$NAME' -> SQL
    param_types: dict[str, str] = field(default_factory=dict)  # '$$NAME' -> datatype
    ctes: dict[NodeId, Cte] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)
    sources: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    # node -> {column its consumers read: SQL type of the reading port}
    consumed: dict[NodeId, dict[str, str]] = field(default_factory=dict)

    def issue(
        self, level: str, code: str, message: str, transformation: str = "", port: str = ""
    ) -> None:
        self.issues.append(
            Issue(
                level=level,
                code=code,
                mapping=self.mapping.name,
                transformation=transformation,
                port=port,
                message=message,
            )
        )

    def ident(self, name: str) -> str:
        return self.dialect.ident(name)

    def cte_name(self, node_id: NodeId) -> str:
        """lower(instance), or <instance>__<group> for one output group of a Router."""
        name = node_id.instance.lower()
        return f"{name}__{node_id.group.lower()}" if node_id.group else name

    # --- reading from upstream ----------------------------------------------------------------

    def single_upstream(
        self, node: GraphNode, side: str | None = None, required: bool = True
    ) -> Cte | None:
        """The one upstream CTE of a transformation, or of one input group/side of it.

        Zero (when required) or several upstreams are reported as errors.
        """
        nodes = node.all_upstreams() if side is None else node.upstreams().get(side, [])
        upstreams = [u for u in nodes if u in self.ctes]
        where = f" for input group {side!r}" if side else ""
        if not upstreams:
            if required:
                self.issue(
                    ERROR,
                    "NO_UPSTREAM",
                    f"no upstream transformation is connected{where}",
                    node.id.instance,
                )
            return None
        if len(upstreams) > 1:
            names = ", ".join(u.instance for u in upstreams)
            self.issue(
                ERROR,
                "MULTIPLE_UPSTREAMS",
                f"{node.type} reads from several upstreams{where} ({names}); "
                "only the first is used",
                node.id.instance,
            )
        return self.ctes[upstreams[0]]

    def upstream_column(
        self, consumer: str, link: Link, upstream: Cte | None, alias: str = ""
    ) -> str:
        """SQL for the upstream column behind a link; null (with an error) if it is not there."""
        cte = self.ctes.get(link.node)
        if cte is None or cte is not upstream:
            return NULL
        if cte.columns is not None and link.field.lower() not in cte.columns:
            self.issue(
                ERROR,
                "BROKEN_CONNECTOR",
                f"{link.node.instance} has no output port {link.field}",
                consumer,
            )
            return NULL
        column = self.ident(link.field)
        return f"{alias}.{column}" if alias else column

    def input_env(
        self,
        node: GraphNode,
        upstream: Cte | None,
        alias: str = "",
        ports: list[Port] | None = None,
    ) -> dict[str, str]:
        """Input port name -> upstream column. An unconnected input port is null + warning.

        `ports` restricts the env to one input group/side; `alias` qualifies the columns.
        """
        env: dict[str, str] = {}
        if ports is None:
            ports = node.transformation.ports if node.transformation else []
        for port in ports:
            if not port.is_input:
                continue
            link = node.link(port.name)
            if link is None:
                self.issue(
                    WARNING,
                    "UNCONNECTED_INPUT",
                    "input port has no incoming connector; null is used",
                    node.id.instance,
                    port.name,
                )
                env[port.name] = NULL
            else:
                env[port.name] = self.upstream_column(node.id.instance, link, upstream, alias)
        return env

    # --- expressions --------------------------------------------------------------------------

    def translate(
        self,
        text: str | None,
        env: dict[str, str],
        types: dict[str, str],
        transformation: str,
        port: str = "",
        allow_aggregates: bool = False,
    ) -> tuple[str, expr.Node | None]:
        """Parse and render one expression. On failure: an error Issue and SQL `null`."""
        if text is None or not text.strip():
            self.issue(ERROR, "MISSING_EXPRESSION", "expression is empty", transformation, port)
            return NULL, None
        try:
            node = expr.parse(text)
        except expr.ExprError as error:
            self.issue(ERROR, "EXPR_ERROR", f"{error}; null was emitted", transformation, port)
            return NULL, None
        sql = self.render_node(node, env, types, transformation, port, allow_aggregates)
        return (NULL, None) if sql is None else (sql, node)

    def render_node(
        self,
        node: expr.Node,
        env: dict[str, str],
        types: dict[str, str],
        transformation: str,
        port: str = "",
        allow_aggregates: bool = False,
    ) -> str | None:
        """Render a parsed expression; None (with an error Issue) when it cannot be rendered."""
        found: list[Issue] = []
        try:
            sql = expr.render(
                node,
                {**env, **self.param_env},
                self.dialect,
                found,
                {**types, **self.param_types},
                allow_aggregates,
            )
        except expr.ExprError as error:
            self.issue(ERROR, "EXPR_ERROR", f"{error}; null was emitted", transformation, port)
            return None
        for issue in found:
            self.issue(issue.level, issue.code, issue.message, transformation, port)
        return sql

    # --- relations ----------------------------------------------------------------------------

    def relation(self, table: Table) -> str:
        """ref() when the source table is a target of this export, otherwise source()."""
        name = table.name.lower()
        if name in {target.lower() for target in self.folder.targets}:
            if name not in self.refs:
                self.refs.append(name)
            return f"{{{{ ref('{name}') }}}}"
        source = (table.owner or table.dbd_name or DEFAULT_SOURCE_NAME).lower()
        self.sources.setdefault((source, name), [c.name.lower() for c in table.columns])
        return f"{{{{ source('{source}', '{name}') }}}}"


Builder = Callable[[GraphNode, BuildContext], list[Cte]]


# --- SQL helpers ------------------------------------------------------------------------------


def as_column(sql: str, name: str) -> str:
    return sql if sql == name else f"{sql} as {name}"


def select_sql(
    columns: list[str],
    source: str | None,
    where: str | None = None,
    distinct: bool = False,
    group_by: list[str] | None = None,
) -> str:
    lines = ["select distinct" if distinct else "select"]
    items = columns or ["*"]
    lines += [f"    {item}," for item in items[:-1]] + [f"    {items[-1]}"]
    if source:
        lines.append(f"from {source}")
    if where:
        lines.append(f"where {where}")
    if group_by:
        lines.append("group by " + ", ".join(group_by))
    return "\n".join(lines)


def indent(text: str) -> str:
    return "\n".join(f"    {line}" for line in text.split("\n"))


def output_names(ctx: BuildContext, node: GraphNode, ports: list[Port]) -> list[str]:
    """Lower-case column names of the output ports; a collision after lower-casing is an error."""
    names = [p.name.lower() for p in ports]
    for name in sorted({n for n in names if names.count(n) > 1}):
        ctx.issue(
            ERROR,
            "IDENTIFIER_COLLISION",
            f"several ports become column {name!r} after lower-casing",
            node.id.instance,
            name,
        )
    return names


def is_yes(value: str) -> bool:
    return value.strip().upper() == "YES"


# --- builders ---------------------------------------------------------------------------------


def build_source_qualifier(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    transformation = node.transformation
    name = node.id.instance
    for attribute, code in (
        ("Sql Query", "SQ_SQL_OVERRIDE"),
        ("User Defined Join", "SQ_USER_JOIN"),
    ):
        if transformation.attribute(attribute).strip():
            ctx.issue(ERROR, code, f"'{attribute}' is not supported and was ignored", name)
    if transformation.attribute("Number Of Sorted Ports", "0").strip() not in ("", "0"):
        ctx.issue(INFO, "SQ_SORTED_PORTS", "'Number Of Sorted Ports' is not emulated", name)

    source_instances = _source_instances(node, ctx)
    if len(source_instances) > 1:
        names = ", ".join(i.name for i in source_instances)
        ctx.issue(
            ERROR,
            "SQ_MULTIPLE_SOURCES",
            f"Source Qualifier joins several sources ({names}); only the first is read",
            name,
        )
    source = source_instances[0] if source_instances else None
    table = ctx.folder.sources.get(source.transformation_name) if source else None
    if table is None:
        ctx.issue(ERROR, "SOURCE_NOT_FOUND", "no source definition found for this qualifier", name)
        table = Table(name=source.transformation_name if source else name)

    ports = [p for p in transformation.ports if p.is_output]
    columns = []
    for port in ports:
        link = node.link(port.name)
        if link is None or source is None or link.node.instance != source.name:
            if link is None:
                ctx.issue(
                    WARNING,
                    "UNCONNECTED_INPUT",
                    "port has no incoming connector from the source; null is used",
                    name,
                    port.name,
                )
            sql = NULL
        else:
            sql = ctx.ident(link.field)
        columns.append(as_column(sql, ctx.ident(port.name)))

    where = transformation.attribute("Source Filter").strip() or None
    if where:
        ctx.issue(
            WARNING,
            "SQ_SOURCE_FILTER",
            "'Source Filter' is source-database SQL and was copied as is",
            name,
        )
    distinct = is_yes(transformation.attribute("Select Distinct"))
    body = select_sql(columns, ctx.relation(table), where, distinct)
    return [Cte(ctx.cte_name(node.id), body, output_names(ctx, node, ports))]


def _source_instances(node: GraphNode, ctx: BuildContext) -> list[Instance]:
    """Source instances read by a Source Qualifier: the associated ones, else the connected."""
    names = list(node.instance.associated_sources)
    for upstream in node.all_upstreams():
        if upstream.instance not in names:
            names.append(upstream.instance)
    return [ctx.mapping.instances[n] for n in names if n in ctx.mapping.instances]


def build_expression(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """Output ports see the current-row value of every variable, so variables are inlined.

    Variables that carry state between rows need window functions; those are computed in a
    helper CTE `<instance>__state` that this CTE then selects from (see variables.py).
    """
    transformation = node.transformation
    name = node.id.instance
    upstream = ctx.single_upstream(node)
    inputs = ctx.input_env(node, upstream)
    types = {p.name: p.datatype for p in transformation.ports if p.is_input or p.is_variable}
    resolver = VariableResolver(node, ctx, inputs, types, upstream)
    env = resolver.env()
    lint_assigned_before_read(resolver)

    outputs = [p for p in transformation.ports if p.is_output and not p.is_variable]
    columns: list[str] = []
    renames: dict[str, str] = {}
    for port in outputs:
        if port.is_input:  # pass-through
            sql, ast = env[port.name], expr.Name(port.name)
        else:
            sql, ast = ctx.translate(port.expression, env, types, name, port.name)
        link = node.link(ast.name) if isinstance(ast, expr.Name) else None
        if link is not None and sql != NULL:
            renames.setdefault(link.field.lower(), port.name.lower())
        columns.append(as_column(sql, ctx.ident(port.name)))

    ctes: list[Cte] = []
    source = upstream.name if upstream else None
    if resolver.layers:
        if upstream is not None and upstream.ordering:
            ctx.issue(
                INFO,
                "ORDERING_TIES",
                "state between rows follows the upstream Sorter keys; if they are not unique, "
                "the order among ties is arbitrary in PowerCenter and in SQL, and the window "
                "functions may break ties differently from each other",
                name,
            )
        state = Cte(f"{ctx.cte_name(node.id)}__state", _state_body(resolver.layers, source))
        ctes.append(state)
        source = state.name
    ordering = propagate_ordering(upstream.ordering if upstream else None, renames)
    names = output_names(ctx, node, outputs)
    return [*ctes, Cte(ctx.cte_name(node.id), select_sql(columns, source), names, ordering)]


def _state_body(layers: dict[int, list[str]], source: str | None) -> str:
    """Upstream columns plus the window columns, one nested select per layer."""
    body = ""
    for level in sorted(layers):
        body = select_sql(["*", *layers[level]], source)
        source = f"(\n{indent(body)}\n)"
    return body


def _pass_through(
    node: GraphNode, ctx: BuildContext, upstream: Cte | None
) -> tuple[dict[str, str], list[Port], list[str], dict[str, str]]:
    """For transformations whose ports are all pass-through: env, output ports, select list
    and upstream-column -> output-column renames."""
    env = ctx.input_env(node, upstream)
    ports = [p for p in node.transformation.ports if p.is_output]
    columns = [as_column(env.get(p.name, NULL), ctx.ident(p.name)) for p in ports]
    renames: dict[str, str] = {}
    for port in ports:
        link = node.link(port.name)
        if link is not None and env.get(port.name) != NULL:
            renames.setdefault(link.field.lower(), port.name.lower())
    return env, ports, columns, renames


def build_filter(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    transformation = node.transformation
    upstream = ctx.single_upstream(node)
    env, ports, columns, renames = _pass_through(node, ctx, upstream)
    types = {p.name: p.datatype for p in transformation.ports}
    condition = transformation.attribute("Filter Condition")
    where = None
    if condition.strip():
        where, _ = ctx.translate(condition, env, types, node.id.instance)
    body = select_sql(columns, upstream.name if upstream else None, where)
    ordering = propagate_ordering(upstream.ordering if upstream else None, renames)
    return [Cte(ctx.cte_name(node.id), body, output_names(ctx, node, ports), ordering)]


def build_sorter(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """A pass-through CTE: SQL gives no row order to a CTE, so the keys are only recorded."""
    transformation = node.transformation
    upstream = ctx.single_upstream(node)
    _, ports, columns, _ = _pass_through(node, ctx, upstream)
    if transformation.attribute("Case Sensitive", "YES").strip().upper() == "NO":
        ctx.issue(
            INFO,
            "SORTER_CASE_INSENSITIVE",
            "'Case Sensitive = NO' is not emulated",
            node.id.instance,
        )
    nulls_low = is_yes(transformation.attribute("Null Treated Low"))
    ordering = tuple(
        SortKey(p.name.lower(), p.sort_direction.upper().startswith("DESC"), nulls_low)
        for p in ports
        if p.is_sort_key
    )
    distinct = is_yes(transformation.attribute("Distinct"))
    body = select_sql(columns, upstream.name if upstream else None, distinct=distinct)
    return [Cte(ctx.cte_name(node.id), body, output_names(ctx, node, ports), ordering or None)]


JOIN_TYPES = {
    "normal join": "inner join",
    "master outer join": "left join",  # keeps all detail rows
    "detail outer join": "right join",  # keeps all master rows
    "full outer join": "full outer join",
}


def build_joiner(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """`from <detail> as d <join> <master> as m on <condition>`."""
    transformation = node.transformation
    name = node.id.instance
    detail = ctx.single_upstream(node, SIDE_DETAIL)
    master = ctx.single_upstream(node, SIDE_MASTER)
    detail_ports = [p for p in transformation.ports if not p.is_master]
    master_ports = [p for p in transformation.ports if p.is_master]
    env = ctx.input_env(node, detail, "d", detail_ports)
    env.update(ctx.input_env(node, master, "m", master_ports))

    ports = [p for p in transformation.ports if p.is_output]
    columns = [as_column(env.get(p.name, NULL), ctx.ident(p.name)) for p in ports]
    join_type = transformation.attribute("Join Type", "Normal Join")
    join = JOIN_TYPES.get(join_type.strip().lower())
    if join is None:
        ctx.issue(
            ERROR, "JOIN_TYPE_UNKNOWN", f"unknown join type {join_type!r}; inner join used", name
        )
        join = "inner join"
    _joiner_notes(node, ctx, join, detail, master)
    types = {p.name: p.datatype for p in transformation.ports}
    condition, _ = ctx.translate(transformation.attribute("Join Condition"), env, types, name)
    if detail and master:
        source = f"{detail.name} as d\n{join} {master.name} as m on {condition}"
    else:  # one side is missing (already reported): read the other one alone
        source = f"{detail.name} as d" if detail else (f"{master.name} as m" if master else None)
    return [Cte(ctx.cte_name(node.id), select_sql(columns, source), output_names(ctx, node, ports))]


def _joiner_notes(
    node: GraphNode, ctx: BuildContext, join: str, detail: Cte | None, master: Cte | None
) -> None:
    """OUTER_JOIN_DIRECTION makes the kept side reviewable; case-insensitive joins are noted."""
    name = node.id.instance
    detail_name = detail.name if detail else "detail"
    master_name = master.name if master else "master"
    notes = {
        "left join": f"all rows of {detail_name} (detail) are kept; rows of {master_name} "
        "(master) without a match are dropped",
        "right join": f"all rows of {master_name} (master) are kept; rows of {detail_name} "
        "(detail) without a match are dropped",
        "full outer join": f"all rows of {detail_name} (detail) and of {master_name} (master) "
        "are kept; no unmatched rows are dropped",
    }
    if join in notes:
        ctx.issue(INFO, "OUTER_JOIN_DIRECTION", f"{join}: {notes[join]}", name)
    sensitive = node.transformation.attribute("Case Sensitive String Comparison", "YES")
    if sensitive.strip().upper() == "NO":
        ctx.issue(
            INFO,
            "JOINER_CASE_INSENSITIVE",
            "'Case Sensitive String Comparison = NO' is not emulated",
            name,
        )


def build_aggregator(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """Group-by ports are plain columns; every other output must be an aggregate."""
    transformation = node.transformation
    name = node.id.instance
    upstream = ctx.single_upstream(node)
    inputs = ctx.input_env(node, upstream)
    types = {p.name: p.datatype for p in transformation.ports if p.is_input or p.is_variable}
    resolver = VariableResolver(node, ctx, inputs, types, upstream, True, stateful=False)
    env = resolver.env()
    aggregate_variables = _aggregate_variables(resolver, ctx.dialect)

    def group_key(port: Port) -> str:
        if port.is_input:
            return env[port.name]
        return ctx.translate(port.expression, env, types, name, port.name)[0]

    keys = {p.name: group_key(p) for p in transformation.ports if _is_group_by(p)}
    ports = [p for p in transformation.ports if p.is_output and not p.is_variable]
    columns: list[str] = []
    for port in ports:
        if port.name in keys:
            sql = keys[port.name]
        else:
            if port.is_input:
                sql, ast = env[port.name], None
            else:
                sql, ast = ctx.translate(port.expression, env, types, name, port.name, True)
            if not _has_aggregate(ast, ctx.dialect, aggregate_variables) and sql != NULL:
                ctx.issue(
                    WARNING,
                    "AGG_NON_AGGREGATE_PORT",
                    "output port is neither group-by nor an aggregate: PowerCenter returns the "
                    "last row of the group, the SQL returns an arbitrary one (any_value)",
                    name,
                    port.name,
                )
                sql = ctx.dialect.any_value(sql)
        columns.append(as_column(sql, ctx.ident(port.name)))
    body = select_sql(
        columns, upstream.name if upstream else None, group_by=list(dict.fromkeys(keys.values()))
    )
    return [Cte(ctx.cte_name(node.id), body, output_names(ctx, node, ports))]


def _is_group_by(port: Port) -> bool:
    return port.expression_type.strip().upper() == "GROUPBY"


def _has_aggregate(node: expr.Node | None, dialect: Dialect, aggregate_variables: set[str]) -> bool:
    """True when the expression calls an aggregate, directly or through a variable port."""
    if node is None:
        return False
    for part in expr.walk(node):
        if isinstance(part, expr.Call) and part.name in dialect.aggregate_functions:
            return True
        if isinstance(part, expr.Name) and part.name.lower() in aggregate_variables:
            return True
    return False


def _aggregate_variables(resolver: VariableResolver, dialect: Dialect) -> set[str]:
    found: set[str] = set()
    for port in resolver.variables:
        if _has_aggregate(resolver.asts.get(port.name.lower()), dialect, found):
            found.add(port.name.lower())
    return found


def build_router(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """One CTE per connected output group: the group's ports, filtered by its condition."""
    transformation = node.transformation
    name = node.id.instance
    upstream = ctx.single_upstream(node)
    env = ctx.input_env(node, upstream)
    by_input = {key.lower(): sql for key, sql in env.items()}
    types = {p.name: p.datatype for p in transformation.ports if p.is_input}
    group = transformation.group(node.id.group)
    ports = [
        p for p in transformation.ports if p.is_output and p.group.lower() == node.id.group.lower()
    ]
    columns = []
    for port in ports:
        if port.ref_field.lower() not in by_input:
            ctx.issue(
                ERROR,
                "BROKEN_CONNECTOR",
                f"REF_FIELD {port.ref_field!r} is not an input port of the router; null is used",
                name,
                port.name,
            )
        columns.append(as_column(by_input.get(port.ref_field.lower(), NULL), ctx.ident(port.name)))

    def condition(of_group) -> str:
        return ctx.translate(of_group.expression, env, types, name, of_group.name)[0]

    if group is not None and "DEFAULT" in group.type.upper():
        others = sorted(
            (g for g in transformation.groups if g.type.strip().upper() == "OUTPUT"),
            key=lambda g: g.order,
        )
        tests = [f"coalesce({condition(g)}, false)" for g in others]
        where = f"not ({' or '.join(tests)})" if tests else None
    elif group is not None:
        where = condition(group)
    else:
        where = None
    body = select_sql(columns, upstream.name if upstream else None, where)
    return [Cte(ctx.cte_name(node.id), body, output_names(ctx, node, ports))]


def build_union(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """`union all` of the input groups in group ORDER.

    An input port feeds the output port named by its FIELDDEPENDENCY; without one, the port at
    the same position within the group is used.
    """
    transformation = node.transformation
    name = node.id.instance
    outputs = [p for p in transformation.ports if p.is_output]
    dependencies = {i.lower(): o.lower() for i, o in transformation.field_dependencies}
    groups = sorted(
        (g for g in transformation.groups if g.type.strip().upper() == "INPUT"),
        key=lambda g: g.order,
    )
    selects: list[str] = []
    for group in groups:
        ports = [p for p in transformation.ports if p.is_input and p.group == group.name]
        upstream = ctx.single_upstream(node, group.name, required=False)
        if upstream is None:
            ctx.issue(
                WARNING,
                "UNCONNECTED_INPUT",
                f"input group {group.name} is not connected; it contributes no rows",
                name,
            )
            continue
        env = ctx.input_env(node, upstream, ports=ports)
        by_output = {
            dependencies[p.name.lower()]: p for p in ports if p.name.lower() in dependencies
        }
        columns = []
        for position, output in enumerate(outputs):
            source = by_output.get(output.name.lower())
            if source is None and position < len(ports):
                source = ports[position]
            sql = env.get(source.name, NULL) if source else NULL
            columns.append(as_column(sql, ctx.ident(output.name)))
        selects.append(select_sql(columns, upstream.name))
    if not selects:
        ctx.issue(ERROR, "NO_UPSTREAM", "no input group of the union is connected", name)
        nulls = [f"{NULL} as {ctx.ident(p.name)}" for p in outputs]
        selects.append(select_sql(nulls, None, "1 = 0"))
    return [
        Cte(ctx.cte_name(node.id), "\nunion all\n".join(selects), output_names(ctx, node, outputs))
    ]


def build_unsupported(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """Fallback for every type without a builder: keeps the SQL parseable and reports an error."""
    ctx.issue(
        ERROR,
        "UNSUPPORTED_TRANSFORMATION",
        f"transformation type {node.type!r} is not supported",
        node.id.instance,
    )
    upstreams = [ctx.ctes[u] for u in node.all_upstreams() if u in ctx.ctes]
    select = f"select * from {upstreams[0].name}" if upstreams else "select null as unsupported"
    return [Cte(ctx.cte_name(node.id), f"{select} -- UNSUPPORTED: {node.type}")]


BUILDERS: dict[str, Builder] = {
    "Source Qualifier": build_source_qualifier,
    "Expression": build_expression,
    "Filter": build_filter,
    "Sorter": build_sorter,
    "Joiner": build_joiner,
    "Aggregator": build_aggregator,
    "Router": build_router,
    "Union": build_union,
}


def build_missing(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    """The instance's definition is not in the export: an empty, typed placeholder CTE.

    It exposes exactly the columns the consumers read, so the rest of the model still parses.
    """
    instance = node.instance
    ctx.issue(
        ERROR,
        "TRANSFORMATION_NOT_FOUND",
        f"the definition of {instance.transformation_name!r} "
        f"({instance.transformation_type or 'unknown type'}) is not in the export - a reusable "
        "transformation, mapplet or shortcut? An empty placeholder was emitted",
        node.id.instance,
    )
    wanted = ctx.consumed.get(node.id, {})
    columns = [f"{ctx.dialect.cast(NULL, t)} as {ctx.ident(c)}" for c, t in wanted.items()]
    columns = columns or [f"{NULL} as placeholder"]
    body = select_sql(columns, None, "1 = 0") + f" -- NOT FOUND: {instance.transformation_name}"
    return [Cte(ctx.cte_name(node.id), body, list(wanted))]


def build_node(node: GraphNode, ctx: BuildContext) -> list[Cte]:
    if node.transformation is None:
        return build_missing(node, ctx)
    return BUILDERS.get(node.type, build_unsupported)(node, ctx)


# --- target -----------------------------------------------------------------------------------


def build_final(
    instance: Instance, table: Table | None, links: dict[str, Link], ctx: BuildContext
) -> Cte:
    """`final`: every target column cast to its type, in target column order."""
    name = instance.name
    upstreams: list[NodeId] = []
    for link in links.values():
        if link.node in ctx.ctes and link.node not in upstreams:
            upstreams.append(link.node)
    upstream = ctx.ctes[upstreams[0]] if upstreams else None
    if upstream is None:
        ctx.issue(ERROR, "TARGET_NOT_CONNECTED", "target has no upstream transformation", name)
    if len(upstreams) > 1:
        ctx.issue(
            ERROR,
            "MULTIPLE_UPSTREAMS",
            "target is loaded from several transformations ("
            + ", ".join(u.instance for u in upstreams)
            + "); only the first is used",
            name,
        )
    lookup = {field_name.lower(): link for field_name, link in links.items()}
    columns: list[str] = []
    names: list[str] = []
    for column in table.columns if table else []:
        type_name = ctx.dialect.map_datatype(column.datatype, column.precision, column.scale)
        if type_name is None:
            ctx.issue(
                WARNING,
                "UNKNOWN_DATATYPE",
                f"unknown datatype {column.datatype!r}; varchar is used",
                name,
                column.name,
            )
            type_name = "varchar"
        link = lookup.get(column.name.lower())
        if link is None:
            ctx.issue(
                WARNING,
                "UNCONNECTED_TARGET_COLUMN",
                "target column is not connected; null is loaded",
                name,
                column.name,
            )
            sql = NULL
        else:
            sql = ctx.upstream_column(name, link, upstream)
        columns.append(f"{ctx.dialect.cast(sql, type_name)} as {ctx.ident(column.name)}")
        names.append(column.name.lower())
    if table is None:  # no definition: load the connected fields without casts
        for field_name, link in links.items():
            sql = ctx.upstream_column(name, link, upstream)
            columns.append(as_column(sql, ctx.ident(field_name)))
            names.append(field_name.lower())
    for duplicate in sorted({n for n in names if names.count(n) > 1}):
        ctx.issue(
            ERROR,
            "IDENTIFIER_COLLISION",
            f"several target columns become {duplicate!r} after lower-casing",
            name,
            duplicate,
        )
    where = None if upstream else "1 = 0"
    return Cte(FINAL_CTE, select_sql(columns, upstream.name if upstream else None, where), names)
