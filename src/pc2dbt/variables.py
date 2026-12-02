"""Variable ports: inlining, state carried between rows, and the assigned-before-read lint.

Per row PowerCenter evaluates input ports, then variable ports top to bottom, then output ports.
Inside a variable port P:
  - a variable defined above P already has its current-row value  -> inline its expression;
  - P itself, or a variable defined below P, still holds the previous row's value.

Two stateful shapes are translated with window functions over the upstream Sorter's ordering:
  - previous-row value of a variable V that depends only on the current row -> lag(V);
  - counter with reset, V = IIF(cond, V + n, start) with literal n and start.
Window functions cannot be nested, so they are computed as extra columns of a helper CTE
(`<instance>__state`), in layers: a column of layer k may use columns of the layers below it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import expr
from .graph import GraphNode
from .model import Port
from .report import ERROR, INFO, WARNING

if TYPE_CHECKING:
    from .transforms import BuildContext, Cte

NULL = "null"
_COMPARISONS = ("=", "<>", "<", "<=", ">", ">=")


class Unsupported(Exception):
    """A previous-row read that matches none of the supported shapes."""


def parse_or_none(text: str | None) -> expr.Node | None:
    try:
        return expr.parse(text or "")
    except expr.ExprError:
        return None


def names_in(node: expr.Node | None) -> set[str]:
    """Lower-case port/variable names referenced by an expression."""
    return {n.lower() for n in expr.referenced_names(node)} if node is not None else set()


class VariableResolver:
    """Resolves every variable port of one transformation to SQL for its current-row value."""

    def __init__(
        self,
        node: GraphNode,
        ctx: BuildContext,
        inputs: dict[str, str],
        types: dict[str, str],
        upstream: Cte | None,
        allow_aggregates: bool = False,
        stateful: bool = True,
    ) -> None:
        self.node = node
        self.ctx = ctx
        self.inputs = inputs
        self.types = types
        self.upstream = upstream
        self.allow_aggregates = allow_aggregates
        self.stateful = stateful
        self.name = node.id.instance
        self.variables = [p for p in node.transformation.ports if p.is_variable]
        self.index = {p.name.lower(): i for i, p in enumerate(self.variables)}
        self.asts = {p.name.lower(): parse_or_none(p.expression) for p in self.variables}
        self.layers: dict[int, list[str]] = {}  # layer -> "<window expression> as <column>"
        self._pure: dict[str, str | None] = {}
        self._value: dict[str, str] = {}
        self._level: dict[str, int] = {}  # highest state layer a variable's SQL depends on
        self._windowed: set[str] = set()  # variables whose SQL contains a window function
        self._lags: dict[str, str] = {}
        self._order: str | None = None

    # --- public -------------------------------------------------------------------------------

    def env(self) -> dict[str, str]:
        """Input ports plus the current-row value of every variable (what an output port sees)."""
        env = dict(self.inputs)
        for port in self.variables:
            env[port.name] = self.value(port)
        return env

    def reads_previous_row(self, port: Port) -> bool:
        return self.pure(port) is None

    # --- current-row values -------------------------------------------------------------------

    def _referenced(self, port: Port) -> list[Port]:
        """Variable ports referenced by a port's expression, in port order."""
        names = names_in(self.asts.get(port.name.lower()))
        return [p for p in self.variables if p.name.lower() in names]

    def _translate(self, port: Port, env: dict[str, str]) -> str:
        sql, ast = self.ctx.translate(
            port.expression, env, self.types, self.name, port.name, self.allow_aggregates
        )
        return sql if ast is None or expr.is_atomic(ast) else f"({sql})"

    def pure(self, port: Port) -> str | None:
        """SQL of a variable that depends only on the current row; None if it reads state."""
        key = port.name.lower()
        if key not in self._pure:
            env = dict(self.inputs)
            ok = True
            for other in self._referenced(port):
                above = self.index[other.name.lower()] < self.index[key]
                sql = self.pure(other) if above else None
                if sql is None:
                    ok = False
                    break
                env[other.name] = sql
            self._pure[key] = self._translate(port, env) if ok else None
        return self._pure[key]

    def value(self, port: Port) -> str:
        """Current-row value of a variable, after it has been assigned on this row."""
        key = port.name.lower()
        if key not in self._value:
            sql = self.pure(port)
            if sql is None:
                try:
                    if not self.stateful:
                        raise Unsupported("state between rows is only translated in an Expression")
                    sql = self._stateful(port)
                except Unsupported as reason:
                    self.ctx.issue(
                        ERROR,
                        "STATEFUL_VARIABLE",
                        f"reads a previous-row value in an unsupported way ({reason}); "
                        "null was emitted",
                        self.name,
                        port.name,
                    )
                    sql = NULL
            self._value[key] = sql
        return self._value[key]

    # --- state between rows -------------------------------------------------------------------

    def _stateful(self, port: Port) -> str:
        key = port.name.lower()
        env = dict(self.inputs)
        level = 0
        windowed = False
        reads_self = False
        for other in self._referenced(port):
            other_key = other.name.lower()
            if other_key == key:
                reads_self = True
            elif self.index[other_key] < self.index[key]:  # assigned above: current row
                env[other.name] = self.value(other)
                level = max(level, self._level.get(other_key, 0))
                windowed |= other_key in self._windowed
            else:  # assigned below: still the previous row's value
                env[other.name] = self._lag(other, port)
                level = max(level, 1)
        if reads_self:
            return self._counter(port, env, level, windowed)
        self._level[key] = level
        if windowed:
            self._windowed.add(key)
        return self._translate(port, env)

    def _lag(self, variable: Port, reader: Port) -> str:
        """Column holding the previous row's value of a current-row-only variable."""
        key = variable.name.lower()
        if key not in self._lags:
            current = self.pure(variable)
            if current is None:
                raise Unsupported(f"{variable.name} itself depends on previous rows")
            column = self.ctx.ident(f"{key}__prev")
            self.layers.setdefault(1, []).append(
                f"lag({current}) over ({self._ordering()}) as {column}"
            )
            self._lags[key] = column
        self.ctx.issue(
            INFO,
            "LAG_FIRST_ROW",
            f"previous-row value of {variable.name}: the first row gives NULL, PowerCenter gives "
            "the datatype default (0, '' or NULL)",
            self.name,
            reader.name,
        )
        return self._lags[key]

    def _counter(self, port: Port, env: dict[str, str], level: int, windowed: bool) -> str:
        """V = IIF(cond, V + n, start): runs restart whenever cond is not true."""
        shape = counter_shape(self.asts.get(port.name.lower()), port.name)
        if shape is None:
            raise Unsupported(
                f"{port.name} reads itself; only IIF(<cond>, {port.name} + <n>, <start>) with "
                "literal <n> and <start> is supported"
            )
        if windowed:
            raise Unsupported("the reset condition depends on another counter")
        condition, step, start = shape
        condition_sql = self.ctx.render_node(condition, env, self.types, self.name, port.name)
        if condition_sql is None:
            raise Unsupported("the reset condition could not be translated")
        key = port.name.lower()
        order = self._ordering()
        group = self.ctx.ident(f"{key}__grp")
        self.layers.setdefault(level + 1, []).append(
            f"sum(case when {condition_sql} then 0 else 1 end) "
            f"over ({order} rows unbounded preceding) as {group}"
        )
        row_number = f"row_number() over (partition by {group} {order})"
        sql = f"{start} + {step} * ({row_number} - 1)"
        if step != start:  # before the first reset the variable starts from 0, not from <start>
            sql = f"case when {group} = 0 then {step} * {row_number} else {sql} end"
        self._level[key] = level + 1
        self._windowed.add(key)
        return f"({sql})"

    def _ordering(self) -> str:
        """`order by ...` from the upstream Sorter; an error and `order by 1` when unknown."""
        if self._order is None:
            keys = self.upstream.ordering if self.upstream else None
            if not keys:
                self.ctx.issue(
                    ERROR,
                    "STATEFUL_NO_ORDERING",
                    "state between rows needs a row order, but no upstream Sorter key could be "
                    "traced to this transformation; 'order by 1' was emitted",
                    self.name,
                )
                self._order = "order by 1"
            else:
                self._order = "order by " + ", ".join(self._sort_key(k) for k in keys)
        return self._order

    def _sort_key(self, key) -> str:
        nulls_first = key.nulls_low != key.descending
        direction = " desc" if key.descending else ""
        return f"{self.ctx.ident(key.column)}{direction} nulls {'first' if nulls_first else 'last'}"


def _literal(node: expr.Node) -> str | None:
    """Text of a numeric literal, possibly negative."""
    if isinstance(node, expr.Number):
        return node.value
    if isinstance(node, expr.Unary) and node.op == "-" and isinstance(node.operand, expr.Number):
        return f"-{node.operand.value}"
    return None


def counter_shape(node: expr.Node | None, variable: str) -> tuple[expr.Node, str, str] | None:
    """Match IIF(cond, V + n, start) and return (cond, n, start); None for any other shape."""
    if not (isinstance(node, expr.Call) and node.name == "IIF" and len(node.args) == 3):
        return None
    condition, increment, start = node.args
    if not (isinstance(increment, expr.Binary) and increment.op == "+"):
        return None
    wanted = variable.lower()
    step = None
    for itself, other in ((increment.left, increment.right), (increment.right, increment.left)):
        if isinstance(itself, expr.Name) and itself.name.lower() == wanted:
            step = _literal(other)
    start_text = _literal(start)
    if step is None or start_text is None or wanted in names_in(condition):
        return None
    return condition, step, start_text


# --- lint: assigned before read ---------------------------------------------------------------


def _compares(node: expr.Node, first: str, second: str) -> bool:
    """True when the expression contains a comparison between the two names."""
    wanted = {first.lower(), second.lower()}
    for part in expr.walk(node):
        if isinstance(part, expr.Binary) and part.op in _COMPARISONS:
            sides = (part.left, part.right)
            names = {s.name.lower() for s in sides if isinstance(s, expr.Name)}
            if names == wanted:
                return True
    return False


def lint_assigned_before_read(resolver: VariableResolver) -> None:
    """Warn when a 'previous value' variable is assigned before the port that reads it.

    V is flagged for reader R when V does not read state itself and either
      1. V's expression is exactly one input port X, R is a variable below V or an output port,
         and R compares V with X (so R compares X with itself), or
      2. V's name contains 'PREV' and R is a variable port below V that references V.
    """
    transformation = resolver.node.transformation
    inputs = {p.name.lower() for p in transformation.ports if p.is_input}
    for variable in resolver.variables:
        key = variable.name.lower()
        if resolver.reads_previous_row(variable):
            continue
        ast = resolver.asts.get(key)
        remembered = ast.name if isinstance(ast, expr.Name) and ast.name.lower() in inputs else None
        for reader in transformation.ports:
            if reader.is_variable:
                reader_key = reader.name.lower()
                below = resolver.index[reader_key] > resolver.index[key]
                reader_ast = resolver.asts.get(reader_key)
            else:
                below = False
                computed = reader.is_output and not reader.is_input
                reader_ast = parse_or_none(reader.expression) if computed else None
            if reader_ast is None or key not in names_in(reader_ast):
                continue
            if reader.is_variable and not below:
                continue
            same_port = remembered is not None and _compares(reader_ast, key, remembered)
            by_name = below and "prev" in key
            if same_port or by_name:
                resolver.ctx.issue(
                    WARNING,
                    "VAR_ASSIGNED_BEFORE_READ",
                    f"{variable.name} is assigned before {reader.name} reads it, so it holds the "
                    "current row's value, not the previous row's"
                    + (f"; comparing it with {remembered} is always true or NULL" * same_port)
                    + ". Translated literally.",
                    resolver.name,
                    reader.name,
                )
