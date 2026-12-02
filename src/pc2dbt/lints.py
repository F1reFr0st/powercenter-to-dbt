"""Checks that do not change the SQL: they report what PowerCenter does and the SQL does not,
or wiring that looks like a mistake. One small function per rule."""

from __future__ import annotations

from . import expr
from .graph import GraphNode, Link
from .model import KIND_SOURCE, Table
from .report import INFO, WARNING
from .transforms import BuildContext
from .variables import parse_or_none

_DECIMAL = {"decimal", "number(p,s)"}
_DOUBLE = {"double", "float", "real", "number"}


def _is_decimal(datatype: str) -> bool:
    return datatype.strip().lower() in _DECIMAL


def _narrows(source: tuple[str, int], scale: int) -> bool:
    """A decimal of `scale` digits receives a decimal with more, or a double."""
    datatype, source_scale = source[0].strip().lower(), source[1]
    return datatype in _DOUBLE or (datatype in _DECIMAL and source_scale > scale)


def _level(sources: list[tuple[str, int]], is_target: bool = False) -> str:
    """Warning when an intermediate port narrows a decimal; info for doubles and target columns."""
    from_decimal = any(datatype.strip().lower() in _DECIMAL for datatype, _ in sources)
    return WARNING if from_decimal and not is_target else INFO


def _describe(name: str, source: tuple[str, int]) -> str:
    return f"{name} ({source[0]}, scale {source[1]})"


def _upstream_type(link: Link, ctx: BuildContext) -> tuple[str, int] | None:
    """(datatype, scale) of the upstream port behind a link.

    Source columns are skipped: they carry database types, and PowerCenter itself chose the
    Source Qualifier port types for them.
    """
    instance = ctx.mapping.instances.get(link.node.instance)
    if instance is None or instance.kind == KIND_SOURCE:
        return None
    transformation = ctx.mapping.transformation_of(instance)
    port = transformation.port(link.field) if transformation else None
    return (port.datatype, port.scale) if port else None


def lint_connector_scale(
    instance: str,
    fields: list[tuple[str, str, int]],
    links: dict[str, Link],
    ctx: BuildContext,
    is_target: bool = False,
) -> None:
    """PORT_SCALE_NARROWING for connectors: `fields` are (name, datatype, scale) of the receiver."""
    by_field = {name.lower(): link for name, link in links.items()}
    effect = (
        "the target cast rounds it"
        if is_target
        else "rounding at this port is not emulated (only the target cast rounds)"
    )
    for name, datatype, scale in fields:
        link = by_field.get(name.lower())
        source = _upstream_type(link, ctx) if link else None
        if source and _is_decimal(datatype) and _narrows(source, scale):
            ctx.issue(
                _level([source], is_target),
                "PORT_SCALE_NARROWING",
                f"decimal scale {scale} receives "
                f"{_describe(link.node.instance + '.' + link.field, source)}; {effect}",
                instance,
                name,
            )


_VALUE_ARGUMENTS = {"SUM": (0,), "MIN": (0,), "MAX": (0,), "AVG": (0,), "NVL": (0, 1)}


def value_names(node: expr.Node | None) -> set[str]:
    """Lower-case names whose value can become the value of the expression.

    Arithmetic, IIF/DECODE results, NVL and SUM/MIN/MAX/AVG pass a value through. Conditions,
    comparisons and every other function (TRUNC, ROUND, COUNT, casts, ...) do not.
    """
    if isinstance(node, expr.Name):
        return {node.name.lower()}
    if isinstance(node, expr.Unary) and node.op == "-":
        return value_names(node.operand)
    if isinstance(node, expr.Binary) and node.op in ("+", "-", "*", "/", "%"):
        return value_names(node.left) | value_names(node.right)
    if isinstance(node, expr.Call):
        if node.name == "IIF":
            results = node.args[1:3]
        elif node.name == "DECODE":
            pairs = node.args[1:]
            results = [*pairs[1::2], *(pairs[-1:] if len(pairs) % 2 else [])]
        else:
            positions = _VALUE_ARGUMENTS.get(node.name, ())
            results = [node.args[i] for i in positions if i < len(node.args)]
        return set().union(*(value_names(arg) for arg in results))
    return set()


def lint_expression_scale(node: GraphNode, ctx: BuildContext) -> None:
    """PORT_SCALE_NARROWING for a computed decimal port whose value comes from a wider decimal
    port or a double port of the same transformation."""
    ports = node.transformation.ports
    readable = {p.name.lower(): p for p in ports if p.is_input or p.is_variable}
    for port in ports:
        computed = port.is_variable or (port.is_output and not port.is_input)
        if not computed or not _is_decimal(port.datatype):
            continue
        read = sorted(value_names(parse_or_none(port.expression)) & readable.keys())
        sources = {
            readable[n].name: (readable[n].datatype, readable[n].scale)
            for n in read
            if n != port.name.lower()
        }
        wider = {name: s for name, s in sources.items() if _narrows(s, port.scale)}
        if wider:
            described = ", ".join(_describe(name, s) for name, s in wider.items())
            ctx.issue(
                _level(list(wider.values())),
                "PORT_SCALE_NARROWING",
                f"decimal scale {port.scale} is computed from {described}; rounding at "
                "this port is not emulated (only the target cast rounds)",
                node.id.instance,
                port.name,
            )


def lint_port_defaults(node: GraphNode, ctx: BuildContext) -> None:
    """PORT_DEFAULT_IGNORED: an input port default replaces NULL in PowerCenter, not in the SQL.

    A default of NULL changes nothing and is not reported.
    """
    for port in node.transformation.ports:
        default = port.default_value.strip()
        if port.is_input and default and default.upper() != "NULL":
            ctx.issue(
                WARNING,
                "PORT_DEFAULT_IGNORED",
                f"default value {default!r} of the input port is not applied to NULLs",
                node.id.instance,
                port.name,
            )


def lint_crossed_connectors(instance: str, links: dict[str, Link], ctx: BuildContext) -> None:
    """CROSSED_CONNECTORS: A feeds B, B feeds C, ..., and the last feeds A (same upstream node).

    One warning per cycle of length >= 2, starting at its alphabetically first member.
    """
    fed_by = {name.lower(): link for name, link in links.items()}  # field <- upstream field
    shown = {name.lower(): name for name in links}
    reported: set[str] = set()
    for start in sorted(fed_by):
        cycle = _cycle_from(start, fed_by)
        if cycle is None or reported & set(cycle):
            continue
        reported.update(cycle)
        feeds = [cycle[0], *reversed(cycle[1:]), cycle[0]]  # walk in the direction of the data
        ctx.issue(
            WARNING,
            "CROSSED_CONNECTORS",
            f"connectors from {links[shown[start]].node.instance} form a cycle of names: "
            + " -> ".join(shown[name] for name in feeds)
            + " (each port feeds the next column). They look swapped. Translated literally.",
            instance,
            shown[start],
        )


def _cycle_from(start: str, fed_by: dict[str, Link]) -> list[str] | None:
    """Fields start, source-of-start, source-of-that, ... if that chain returns to start."""
    node = fed_by[start].node
    chain = [start]
    current = fed_by[start].field.lower()
    while current != start:
        link = fed_by.get(current)
        if link is None or link.node != node or current in chain:
            return None
        chain.append(current)
        current = link.field.lower()
    return chain if len(chain) >= 2 else None


def lint_node(node: GraphNode, ctx: BuildContext) -> None:
    """Every rule that applies to one transformation instance."""
    lint_crossed_connectors(node.id.instance, node.inputs, ctx)
    if node.transformation is None:
        return
    receivers = [(p.name, p.datatype, p.scale) for p in node.transformation.ports if p.is_input]
    lint_connector_scale(node.id.instance, receivers, node.inputs, ctx)
    lint_expression_scale(node, ctx)
    lint_port_defaults(node, ctx)


def lint_target(
    instance: str, table: Table | None, links: dict[str, Link], ctx: BuildContext
) -> None:
    lint_crossed_connectors(instance, links, ctx)
    columns = [(c.name, c.datatype, c.scale) for c in (table.columns if table else [])]
    lint_connector_scale(instance, columns, links, ctx, is_target=True)
