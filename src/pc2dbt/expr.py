"""PowerCenter expression language: tokenizer, recursive-descent parser, AST and SQL renderer.

Grammar, lowest to highest precedence:
    OR, AND, NOT, comparison, ||, + -, * / %, unary -, primary
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .dialect import KIND_DATE, Dialect, datatype_kind
from .report import ERROR, INFO, WARNING, Issue


class ExprError(Exception):
    """Syntax error, unknown name or wrong number of arguments."""


# --- AST ------------------------------------------------------------------------------------


class Node:
    """Base class of all AST nodes."""


@dataclass(frozen=True)
class Number(Node):
    value: str  # literal text as written, so no precision is lost

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", str(self.value))


@dataclass(frozen=True)
class String(Node):
    value: str  # unescaped content, without the surrounding quotes


@dataclass(frozen=True)
class Name(Node):
    name: str  # port or variable name, original case


@dataclass(frozen=True)
class Param(Node):
    name: str  # mapping parameter including the leading '$$'

    def __post_init__(self) -> None:
        if not self.name.startswith("$$"):
            object.__setattr__(self, "name", "$$" + self.name)


@dataclass(frozen=True)
class Star(Node):
    pass


@dataclass(frozen=True)
class Call(Node):
    name: str  # upper-case function name
    args: tuple[Node, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", self.name.upper())
        object.__setattr__(self, "args", tuple(self.args))


@dataclass(frozen=True)
class Unary(Node):
    op: str  # 'NOT' or '-'
    operand: Node

    def __post_init__(self) -> None:
        object.__setattr__(self, "op", self.op.upper())


@dataclass(frozen=True)
class Binary(Node):
    op: str  # OR AND = <> < <= > >= || + - * / %
    left: Node
    right: Node

    def __post_init__(self) -> None:
        object.__setattr__(self, "op", _NOT_EQUAL.get(self.op, self.op.upper()))


_NOT_EQUAL = {"!=": "<>", "^=": "<>"}
_COMPARISONS = ("=", "<>", "<", "<=", ">", ">=")
_PRECEDENCE = {"OR": 1, "AND": 2, "NOT": 3, "||": 5, "+": 6, "-": 6, "*": 7, "/": 7, "%": 7}
_PRECEDENCE.update(dict.fromkeys(_COMPARISONS, 4))
_UNARY_MINUS_PRECEDENCE = 8
_ASSOCIATIVE = {"OR", "AND", "||", "+", "*"}

# Bare names with a fixed meaning (only used when no port of that name exists).
_CONSTANTS = {"NULL": "null", "TRUE": "true", "FALSE": "false"}
_CLOCK_NAMES = {"SYSDATE", "SESSSTARTTIME"}


# --- tokenizer --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str  # NUM STR NAME PARAM OP ( ) , END
    text: str
    pos: int


_TWO_CHAR_OPS = ("!=", "<>", "^=", "<=", ">=", "||")
_ONE_CHAR_OPS = "=<>+-*/%"


def _is_name_char(ch: str) -> bool:
    return ch.isalnum() or ch in "_#$"


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos, size = 0, len(text)
    while pos < size:
        ch = text[pos]
        two = text[pos : pos + 2]
        if ch.isspace():
            pos += 1
        elif two in ("--", "//"):
            end = text.find("\n", pos)
            pos = size if end == -1 else end
        elif ch.isdigit() or (ch == "." and text[pos + 1 : pos + 2].isdigit()):
            end = _scan_number(text, pos)
            tokens.append(Token("NUM", text[pos:end], pos))
            pos = end
        elif ch == "'":
            value, end = _scan_string(text, pos)
            tokens.append(Token("STR", value, pos))
            pos = end
        elif two == "$$":
            end = pos + 2
            while end < size and _is_name_char(text[end]):
                end += 1
            if end == pos + 2:
                raise ExprError(f"'$$' without a parameter name at position {pos}")
            tokens.append(Token("PARAM", text[pos:end], pos))
            pos = end
        elif ch.isalpha() or ch == "_":
            end = pos
            while end < size and _is_name_char(text[end]):
                end += 1
            tokens.append(Token("NAME", text[pos:end], pos))
            pos = end
        elif two in _TWO_CHAR_OPS:
            tokens.append(Token("OP", two, pos))
            pos += 2
        elif ch in _ONE_CHAR_OPS:
            tokens.append(Token("OP", ch, pos))
            pos += 1
        elif ch in "(),":
            tokens.append(Token(ch, ch, pos))
            pos += 1
        else:
            raise ExprError(f"unexpected character {ch!r} at position {pos}")
    tokens.append(Token("END", "", size))
    return tokens


def _scan_number(text: str, pos: int) -> int:
    end = pos
    seen_dot = False
    while end < len(text) and (text[end].isdigit() or (text[end] == "." and not seen_dot)):
        seen_dot |= text[end] == "."
        end += 1
    return end


def _scan_string(text: str, pos: int) -> tuple[str, int]:
    """Return (unescaped value, index after the closing quote). '' inside is one quote."""
    chars: list[str] = []
    end = pos + 1
    while end < len(text):
        if text[end] == "'":
            if text[end + 1 : end + 2] == "'":
                chars.append("'")
                end += 2
                continue
            return "".join(chars), end + 1
        chars.append(text[end])
        end += 1
    raise ExprError(f"unterminated string starting at position {pos}")


# --- parser -----------------------------------------------------------------------------------


class _Parser:
    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.index = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.current
        self.index += 1
        return token

    def at_keyword(self, word: str) -> bool:
        return self.current.kind == "NAME" and self.current.text.upper() == word

    def at_op(self, *ops: str) -> bool:
        return self.current.kind == "OP" and self.current.text in ops

    def expect(self, kind: str) -> Token:
        if self.current.kind != kind:
            raise ExprError(
                f"expected {kind!r} but found {self.current.text!r} at position {self.current.pos}"
            )
        return self.advance()

    def parse(self) -> Node:
        node = self.or_expr()
        if self.current.kind != "END":
            raise ExprError(f"unexpected {self.current.text!r} at position {self.current.pos}")
        return node

    def or_expr(self) -> Node:
        node = self.and_expr()
        while self.at_keyword("OR"):
            self.advance()
            node = Binary("OR", node, self.and_expr())
        return node

    def and_expr(self) -> Node:
        node = self.not_expr()
        while self.at_keyword("AND"):
            self.advance()
            node = Binary("AND", node, self.not_expr())
        return node

    def not_expr(self) -> Node:
        if self.at_keyword("NOT"):
            self.advance()
            return Unary("NOT", self.not_expr())
        return self.comparison()

    def comparison(self) -> Node:
        node = self.concat()
        while self.at_op("=", "!=", "<>", "^=", "<", "<=", ">", ">="):
            op = self.advance().text
            node = Binary(op, node, self.concat())
        return node

    def concat(self) -> Node:
        node = self.additive()
        while self.at_op("||"):
            self.advance()
            node = Binary("||", node, self.additive())
        return node

    def additive(self) -> Node:
        node = self.multiplicative()
        while self.at_op("+", "-"):
            op = self.advance().text
            node = Binary(op, node, self.multiplicative())
        return node

    def multiplicative(self) -> Node:
        node = self.unary()
        while self.at_op("*", "/", "%"):
            op = self.advance().text
            node = Binary(op, node, self.unary())
        return node

    def unary(self) -> Node:
        if self.at_op("-"):
            self.advance()
            return Unary("-", self.unary())
        if self.at_op("+"):
            self.advance()
            return self.unary()
        return self.primary()

    def primary(self) -> Node:
        token = self.advance()
        if token.kind == "NUM":
            return Number(token.text)
        if token.kind == "STR":
            return String(token.text)
        if token.kind == "PARAM":
            return Param(token.text)
        if token.kind == "OP" and token.text == "*":
            return Star()
        if token.kind == "(":
            node = self.or_expr()
            self.expect(")")
            return node
        if token.kind == "NAME":
            if token.text.upper() in ("AND", "OR", "NOT"):
                raise ExprError(f"unexpected keyword {token.text!r} at position {token.pos}")
            if self.current.kind == "(":
                return Call(token.text, self.arguments())
            return Name(token.text)
        found = token.text or "end of expression"
        raise ExprError(f"unexpected {found!r} at position {token.pos}")

    def arguments(self) -> tuple[Node, ...]:
        self.expect("(")
        args: list[Node] = []
        if self.current.kind != ")":
            args.append(self.or_expr())
            while self.current.kind == ",":
                self.advance()
                args.append(self.or_expr())
        self.expect(")")
        return tuple(args)


def parse(text: str) -> Node:
    """Parse a PowerCenter expression. Raises ExprError on syntax errors."""
    return _Parser(tokenize(text)).parse()


def children(node: Node) -> tuple[Node, ...]:
    if isinstance(node, Call):
        return node.args
    if isinstance(node, Unary):
        return (node.operand,)
    if isinstance(node, Binary):
        return (node.left, node.right)
    return ()


def walk(node: Node):
    """Yield the node and all its descendants, depth first."""
    yield node
    for child in children(node):
        yield from walk(child)


def referenced_names(node: Node) -> set[str]:
    """Port/variable names used by the expression, original case. `$$` parameters are excluded."""
    reserved = _CONSTANTS.keys() | _CLOCK_NAMES
    return {n.name for n in walk(node) if isinstance(n, Name) and n.name.upper() not in reserved}


def is_atomic(node: Node) -> bool:
    """True when the rendered SQL reads well inside a larger expression without parentheses.

    Operators need parentheses for correctness; CASE expressions get them for readability.
    """
    if isinstance(node, Call):
        return node.name not in ("IIF", "DECODE")
    return not isinstance(node, Binary | Unary)


# --- renderer ---------------------------------------------------------------------------------


def render(
    node: Node,
    env: Mapping[str, str],
    dialect: Dialect,
    issues: list[Issue] | None = None,
    types: Mapping[str, str] | None = None,
    allow_aggregates: bool = True,
) -> str:
    """Render an AST as SQL.

    env    maps a port/variable name, or a '$$PARAM', to the SQL text it resolves to
           (case-insensitive). A port name missing from env raises ExprError.
    types  optionally maps the same names to PowerCenter datatypes; only used to pick the date or
           numeric flavour of TRUNC.
    Issues are appended to `issues` without location; the caller knows mapping and port.
    """
    sink = issues if issues is not None else []
    return _Renderer(env, dialect, sink, types or {}, allow_aggregates).expr(node)


class _Renderer:
    def __init__(
        self,
        env: Mapping[str, str],
        dialect: Dialect,
        issues: list[Issue],
        types: Mapping[str, str],
        allow_aggregates: bool,
    ) -> None:
        self.env = {key.lower(): value for key, value in env.items()}
        self.types = {key.lower(): value for key, value in types.items()}
        self.dialect = dialect
        self.issues = issues
        self.allow_aggregates = allow_aggregates
        self.functions = {
            "IIF": self._iif,
            "DECODE": self._decode,
            "ISNULL": self._isnull,
            "NVL": self._nvl,
            "DATE_DIFF": self._date_diff,
            "TO_DATE": self._to_date,
            "TO_CHAR": self._to_char,
        }

    def issue(self, level: str, code: str, message: str) -> None:
        self.issues.append(Issue(level=level, code=code, message=message))

    # --- nodes --------------------------------------------------------------------------------

    def expr(self, node: Node, want_date: bool = False) -> str:
        if isinstance(node, Number):
            return node.value
        if isinstance(node, String):
            return self.dialect.string_literal(node.value)
        if isinstance(node, Name):
            return self._name(node)
        if isinstance(node, Param):
            return self._param(node)
        if isinstance(node, Star):
            return "*"
        if isinstance(node, Unary):
            return self._unary(node)
        if isinstance(node, Binary):
            return self._binary(node)
        if isinstance(node, Call):
            return self._call(node, want_date)
        raise ExprError(f"cannot render {node!r}")

    def _name(self, node: Name) -> str:
        key = node.name.lower()
        if key in self.env:
            return self.env[key]
        upper = node.name.upper()
        if upper in _CONSTANTS:
            return _CONSTANTS[upper]
        if upper in _CLOCK_NAMES:
            self.issue(
                WARNING,
                "NON_DETERMINISTIC",
                f"{upper} becomes the query run time; results change between runs",
            )
            return self.dialect.current_timestamp()
        raise ExprError(f"unknown port or variable {node.name!r}")

    def _param(self, node: Param) -> str:
        key = node.name.lower()
        if key in self.env:
            return self.env[key]
        self.issue(ERROR, "PARAM_UNDEFINED", f"mapping parameter {node.name} is not defined")
        return self.dialect.param(key.lstrip("$"), "", "varchar")

    def _unary(self, node: Unary) -> str:
        if node.op == "NOT":
            return "not " + self._operand(node.operand, _PRECEDENCE["NOT"], tight=False)
        inner = self._operand(node.operand, _UNARY_MINUS_PRECEDENCE, tight=False)
        return f"-({inner})" if inner.startswith("-") else f"-{inner}"

    def _binary(self, node: Binary) -> str:
        precedence = _PRECEDENCE[node.op]
        if node.op == "||":
            self.issue(
                INFO,
                "CONCAT_NULL",
                "PowerCenter treats NULL as an empty string in '||'; SQL returns NULL",
            )
        if node.op == "/":
            self.issue(
                INFO,
                "DIVISION_BY_ZERO",
                "PowerCenter raises a row error on division by zero; the SQL does not "
                "(NULL or infinity, depending on the database settings)",
            )
        left = self._operand(node.left, precedence, tight=node.op in _COMPARISONS)
        right = self._operand(node.right, precedence, tight=node.op not in _ASSOCIATIVE)
        return f"{left} {node.op.lower()} {right}"

    def _operand(self, node: Node, parent_precedence: int, tight: bool) -> str:
        """Render a child, adding parentheses when its operator binds weaker than the parent.

        `tight` also parenthesises a child of equal precedence (right side of '-' or '/').
        """
        sql = self.expr(node)
        if isinstance(node, Binary):
            own = _PRECEDENCE[node.op]
        elif isinstance(node, Unary):
            own = _PRECEDENCE["NOT"] if node.op == "NOT" else _UNARY_MINUS_PRECEDENCE
        else:
            return sql
        needs_parens = own < parent_precedence or (tight and own == parent_precedence)
        return f"({sql})" if needs_parens else sql

    # --- functions ----------------------------------------------------------------------------

    def _call(self, node: Call, want_date: bool) -> str:
        dialect = self.dialect
        if node.name == "TRUNC":
            return self._trunc(node, want_date)
        if node.name in self.functions:
            return self.functions[node.name](node)
        if node.name in dialect.aggregate_functions:
            return self._aggregate(node)
        if node.name in dialect.cast_functions:
            return self._cast(node)
        if node.name == "SUBSTR":
            return self._substr(node)
        args = ", ".join(self.expr(arg) for arg in node.args)
        if node.name in dialect.simple_functions:
            if node.name == "CONCAT":
                self.issue(
                    INFO,
                    "CONCAT_NULL",
                    "CONCAT returns NULL in PowerCenter only if both arguments are NULL; "
                    "the SQL function treats NULL as an empty string",
                )
            return f"{dialect.simple_functions[node.name]}({args})"
        self.issue(
            ERROR, "UNKNOWN_FUNCTION", f"function {node.name} is not supported; emitted verbatim"
        )
        return f"{node.name.lower()}({args})"

    def _substr(self, node: Call) -> str:
        """PowerCenter treats start position 0 as 1; SQL does not."""
        self._arity(node, 2, 3)
        args = [self.expr(arg) for arg in node.args]
        start = node.args[1]
        if isinstance(start, Number):
            if float(start.value) == 0:
                args[1] = "1"
        else:
            self.issue(
                INFO,
                "SUBSTR_START_ZERO",
                "SUBSTR start is not a literal: PowerCenter treats 0 as 1, the SQL does not",
            )
        name = self.dialect.simple_functions.get("SUBSTR", "substr")
        return f"{name}({', '.join(args)})"

    def _arity(self, node: Call, low: int, high: int | None) -> None:
        count = len(node.args)
        if count < low or (high is not None and count > high):
            wanted = f"{low}" if high == low else f"{low}..{high if high is not None else 'n'}"
            raise ExprError(f"{node.name} expects {wanted} arguments, got {count}")

    def _iif(self, node: Call) -> str:
        """IIF chains nested in the else branch become one flat CASE."""
        parts = ["case"]
        current = node
        while True:
            self._arity(current, 2, 3)
            condition, value = current.args[0], current.args[1]
            parts.append(f"when {self.expr(condition)} then {self.expr(value)}")
            if len(current.args) == 2:
                self.issue(
                    WARNING,
                    "IIF_NO_ELSE",
                    "IIF without an else value returns 0 or '' in PowerCenter; the SQL gives NULL",
                )
                parts.append("else null")
                break
            otherwise = current.args[2]
            if isinstance(otherwise, Call) and otherwise.name == "IIF":
                current = otherwise
                continue
            parts.append(f"else {self.expr(otherwise)}")
            break
        return " ".join(parts) + " end"

    def _decode(self, node: Call) -> str:
        self._arity(node, 3, None)
        value = self._operand(node.args[0], _PRECEDENCE["="], tight=True)
        rest = node.args[1:]
        parts = ["case"]
        for index in range(0, len(rest) - 1, 2):
            search = self._operand(rest[index], _PRECEDENCE["="], tight=True)
            parts.append(f"when {value} = {search} then {self.expr(rest[index + 1])}")
        default = self.expr(rest[-1]) if len(rest) % 2 == 1 else "null"
        parts.append(f"else {default}")
        return " ".join(parts) + " end"

    def _isnull(self, node: Call) -> str:
        self._arity(node, 1, 1)
        return f"({self._operand(node.args[0], _PRECEDENCE['='], tight=True)} is null)"

    def _nvl(self, node: Call) -> str:
        self._arity(node, 2, 2)
        return f"coalesce({self.expr(node.args[0])}, {self.expr(node.args[1])})"

    def _aggregate(self, node: Call) -> str:
        """SUM(x) or PowerCenter's SUM(x, filter_condition)."""
        self._arity(node, 1, 2)
        if not self.allow_aggregates:
            self.issue(
                ERROR,
                "AGGREGATE_OUTSIDE_AGGREGATOR",
                f"{node.name} is only legal inside an Aggregator transformation",
            )
        sql = f"{self.dialect.aggregate_functions[node.name]}({self.expr(node.args[0])})"
        if len(node.args) == 2:
            sql += f" filter (where {self.expr(node.args[1])})"
        return sql

    def _cast(self, node: Call) -> str:
        self._arity(node, 1, 2)
        type_name = self.dialect.cast_functions[node.name]
        extra = node.args[1] if len(node.args) == 2 else None
        if node.name == "TO_DECIMAL":
            if isinstance(extra, Number) and extra.value.isdigit():
                type_name = f"{type_name}(28, {extra.value})"
            else:
                self.issue(
                    WARNING,
                    "TO_DECIMAL_SCALE",
                    "TO_DECIMAL without a literal scale: scale 10 is assumed",
                )
                type_name = f"{type_name}(28, 10)"
        elif extra is not None:
            self.issue(
                WARNING,
                "CAST_ARGUMENT_IGNORED",
                f"second argument of {node.name} (truncation flag) is ignored",
            )
        return self.dialect.cast(self.expr(node.args[0]), type_name)

    def _trunc(self, node: Call, want_date: bool = False) -> str:
        self._arity(node, 1, 2)
        value = node.args[0]
        if len(node.args) == 2:
            second = node.args[1]
            if isinstance(second, String):
                return self.dialect.date_trunc(self._unit(node, second), self.expr(value, True))
            return self.dialect.numeric_trunc(self.expr(value), self.expr(second))
        kind = self._kind(value) or (KIND_DATE if want_date else None)
        if kind is None:
            self.issue(
                WARNING,
                "TRUNC_TYPE_UNKNOWN",
                "cannot tell whether TRUNC truncates a date or a number; numeric trunc assumed",
            )
        if kind == KIND_DATE:
            return self.dialect.date_trunc("day", self.expr(value, True))
        return self.dialect.numeric_trunc(self.expr(value))

    def _unit(self, node: Call, fmt: Node) -> str:
        """Date part named by a format argument such as 'DD'; falls back to day with an error."""
        unit = self.dialect.date_unit(fmt.value) if isinstance(fmt, String) else None
        if unit is None:
            shown = fmt.value if isinstance(fmt, String) else "<expression>"
            self.issue(
                ERROR,
                "DATE_UNIT_UNKNOWN",
                f"{node.name}: unsupported date part {shown!r}; 'day' was emitted instead",
            )
            return "day"
        return unit

    def _date_diff(self, node: Call) -> str:
        self._arity(node, 3, 3)
        first = self.expr(node.args[0], True)
        second = self.expr(node.args[1], True)
        unit = self._unit(node, node.args[2])
        self.issue(
            INFO,
            "DATE_DIFF_SEMANTICS",
            "DATE_DIFF returns a fractional number in PowerCenter; "
            "the SQL counts whole unit boundaries",
        )
        return self.dialect.date_diff(unit, second, first)

    def _format(self, node: Call, fmt: Node) -> str:
        """Translate a date format literal; a non-literal format cannot be translated."""
        if not isinstance(fmt, String):
            self.issue(
                ERROR,
                "DATE_FORMAT_UNKNOWN",
                f"{node.name}: the format is not a string literal and was not translated",
            )
            return self.expr(fmt)
        translated = self.dialect.translate_date_format(fmt.value)
        for token in translated.unknown_tokens:
            self.issue(
                ERROR,
                "DATE_FORMAT_UNKNOWN",
                f"{node.name}: unsupported format token {token!r} in {fmt.value!r}",
            )
        if translated.two_digit_year:
            self.issue(
                WARNING,
                "TWO_DIGIT_YEAR",
                f"{node.name}: two-digit year in {fmt.value!r}; century rules differ",
            )
        return self.dialect.string_literal(translated.text)

    def _to_date(self, node: Call) -> str:
        self._arity(node, 1, 2)
        value = self.expr(node.args[0])
        if len(node.args) == 1:
            self.issue(
                WARNING,
                "TO_DATE_NO_FORMAT",
                "TO_DATE without a format uses the session date format; a plain cast was emitted",
            )
            return self.dialect.cast(value, "timestamp")
        return self.dialect.parse_date(value, self._format(node, node.args[1]))

    def _to_char(self, node: Call) -> str:
        self._arity(node, 1, 2)
        if len(node.args) == 1:
            return self.dialect.cast(self.expr(node.args[0]), "varchar")
        value = self.expr(node.args[0], True)
        return self.dialect.format_date(value, self._format(node, node.args[1]))

    # --- static typing, just enough for TRUNC -------------------------------------------------

    def _kind(self, node: Node) -> str | None:
        """Date, number or string for a plain port or `$$` parameter of known datatype."""
        if isinstance(node, Name | Param) and node.name.lower() in self.types:
            return datatype_kind(self.types[node.name.lower()])
        return None
