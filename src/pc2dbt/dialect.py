"""SQL dialect layer: everything whose spelling depends on the target database.

`expr.py` knows PowerCenter semantics (arity, NULL rules, what deserves an Issue); a `Dialect`
only knows how the target database writes a function call, a type name or a date format.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

KIND_DATE = "date"
KIND_NUMBER = "number"
KIND_STRING = "string"

_STRING_TYPES = {"varchar2", "varchar", "char", "nvarchar2", "string", "nstring", "text"}
_DECIMAL_TYPES = {"number(p,s)", "decimal"}
_INTEGER_TYPES = {"integer", "small integer"}
_DOUBLE_TYPES = {"double", "float", "real"}
_DATE_TYPES = {"date", "timestamp", "date/time"}

# PowerCenter default formats for date literals in mapping variable defaults.
_PARAM_DATE_FORMATS = (
    "%m/%d/%Y %H:%M:%S.%f",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d",
)


def datatype_kind(datatype: str) -> str | None:
    """Coarse family of a PowerCenter datatype: date, number, string or None if unknown."""
    name = datatype.strip().lower()
    if name in _DATE_TYPES:
        return KIND_DATE
    if name in _STRING_TYPES:
        return KIND_STRING
    if name in _DECIMAL_TYPES | _INTEGER_TYPES | _DOUBLE_TYPES | {"number", "bigint"}:
        return KIND_NUMBER
    return None


def normalise_date_default(value: str) -> str | None:
    """'12/31/2025 00:00:00' -> '2025-12-31 00:00:00'. None when the text is not a known format."""
    text = value.strip()
    for fmt in _PARAM_DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.strftime("%Y-%m-%d %H:%M:%S")
    return None


@dataclass
class DateFormat:
    """Result of translating a PowerCenter date format string."""

    text: str
    unknown_tokens: list[str] = field(default_factory=list)
    two_digit_year: bool = False


class Dialect:
    """Base dialect. Subclasses fill the tables and override the fragment builders they need."""

    name = "generic"
    max_decimal_precision = 38
    reserved_words: frozenset[str] = frozenset()
    # PowerCenter function -> same-shaped function in the target database.
    simple_functions: dict[str, str] = {}
    aggregate_functions: dict[str, str] = {}
    # PowerCenter conversion function -> target type name.
    cast_functions: dict[str, str] = {}
    # PowerCenter date format token -> target token, and format -> date part.
    date_tokens: dict[str, str] = {}
    two_digit_year_tokens: frozenset[str] = frozenset({"YY", "RR"})
    date_units: dict[str, str] = {}

    # --- identifiers and literals -------------------------------------------------------------

    def ident(self, name: str) -> str:
        """Lower-case an identifier, quoting it only when the database would not accept it bare."""
        lowered = name.lower()
        if re.fullmatch(r"[a-z_][a-z0-9_]*", lowered) and lowered not in self.reserved_words:
            return lowered
        return '"' + lowered.replace('"', '""') + '"'

    def string_literal(self, value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    # --- datatypes ----------------------------------------------------------------------------

    def map_datatype(self, datatype: str, precision: int = 0, scale: int = 0) -> str | None:
        """PowerCenter/Oracle datatype -> target type, or None when the datatype is unknown."""
        name = datatype.strip().lower()
        if name in _STRING_TYPES:
            return "varchar"
        if name == "number":  # Oracle NUMBER without precision: PowerCenter treats it as double
            return "double"
        if name in _DECIMAL_TYPES:
            return self._decimal(precision if precision > 0 else 18, scale)
        if name in _INTEGER_TYPES:
            return "integer"
        if name == "bigint":
            return "bigint"
        if name in _DOUBLE_TYPES:
            return "double"
        if name in _DATE_TYPES:
            return "timestamp"
        return None

    def _decimal(self, precision: int, scale: int) -> str:
        precision = min(precision, self.max_decimal_precision)
        scale = max(0, min(scale, precision))
        return f"decimal({precision}, {scale})"

    def cast(self, sql: str, type_name: str) -> str:
        return f"cast({sql} as {type_name})"

    # --- dates --------------------------------------------------------------------------------

    def translate_date_format(self, fmt: str) -> DateFormat:
        """Translate token by token, longest token first; punctuation is copied through."""
        tokens = sorted(self.date_tokens, key=len, reverse=True)
        result = DateFormat(text="")
        upper = fmt.upper()
        pos = 0
        while pos < len(fmt):
            token = next((t for t in tokens if upper.startswith(t, pos)), None)
            if token is not None:
                result.text += self.date_tokens[token]
                result.two_digit_year |= token in self.two_digit_year_tokens
                pos += len(token)
            elif fmt[pos].isalnum():
                end = pos
                while end < len(fmt) and fmt[end].isalnum():
                    end += 1
                result.unknown_tokens.append(fmt[pos:end])
                result.text += fmt[pos:end]
                pos = end
            else:
                result.text += "%%" if fmt[pos] == "%" else fmt[pos]
                pos += 1
        return result

    def date_unit(self, fmt: str) -> str | None:
        return self.date_units.get(fmt.strip().upper())

    def date_trunc(self, unit: str, sql: str) -> str:
        return f"date_trunc('{unit}', {sql})"

    def date_diff(self, unit: str, start_sql: str, end_sql: str) -> str:
        """Number of `unit` boundaries from start to end (end - start)."""
        return f"date_diff('{unit}', {start_sql}, {end_sql})"

    def parse_date(self, sql: str, fmt_sql: str) -> str:
        return f"strptime({sql}, {fmt_sql})"

    def format_date(self, sql: str, fmt_sql: str) -> str:
        return f"strftime({sql}, {fmt_sql})"

    def current_timestamp(self) -> str:
        return "current_timestamp"

    def any_value(self, sql: str) -> str:
        return f"any_value({sql})"

    def numeric_trunc(self, sql: str, digits_sql: str | None = None) -> str:
        return f"trunc({sql})" if digits_sql is None else f"trunc({sql}, {digits_sql})"

    # --- mapping parameters -------------------------------------------------------------------

    def param(self, var_name: str, default: str, type_name: str) -> str:
        """A `$$PARAM` as a typed dbt variable."""
        safe_default = default.replace("\\", "\\\\").replace('"', '\\"').replace("'", "''")
        return f'cast(\'{{{{ var("{var_name}", "{safe_default}") }}}}\' as {type_name})'


class DuckDBDialect(Dialect):
    name = "duckdb"
    simple_functions = {
        "LTRIM": "ltrim",
        "RTRIM": "rtrim",
        "UPPER": "upper",
        "LOWER": "lower",
        "LENGTH": "length",
        "SUBSTR": "substr",
        "ROUND": "round",
        "ABS": "abs",
        "CONCAT": "concat",
    }
    aggregate_functions = {
        "SUM": "sum",
        "COUNT": "count",
        "MIN": "min",
        "MAX": "max",
        "AVG": "avg",
    }
    cast_functions = {
        "TO_INTEGER": "integer",
        "TO_BIGINT": "bigint",
        "TO_DECIMAL": "decimal",
        "TO_FLOAT": "double",
    }
    date_tokens = {
        "YYYY": "%Y",
        "YY": "%y",
        "RR": "%y",
        "MM": "%m",
        "MON": "%b",
        "DD": "%d",
        "HH24": "%H",
        "HH12": "%I",
        "HH": "%I",
        "MI": "%M",
        "SS": "%S",
    }
    date_units = {
        "YYYY": "year",
        "YYY": "year",
        "YY": "year",
        "Y": "year",
        "MM": "month",
        "MON": "month",
        "MONTH": "month",
        "DD": "day",
        "DDD": "day",
        "DY": "day",
        "DAY": "day",
        "D": "day",
        "HH": "hour",
        "HH12": "hour",
        "HH24": "hour",
        "MI": "minute",
        "SS": "second",
        "MS": "millisecond",
        "US": "microsecond",
    }
    # Keywords DuckDB does not accept as a bare column name: categories 'reserved' and
    # 'type_function' of duckdb_keywords() (DuckDB 2.0). Quoting one too many is harmless.
    reserved_words = frozenset(
        (  # noqa: SIM905
            "all analyse analyze and anti any array as asc asof asymmetric at "
            "authorization binary both by case cast check collate collation column columns "
            "concurrently constraint create cross default deferrable desc describe "
            "distinct do else end except false fetch for foreign freeze from full "
            "generated glob group having ilike in initially inner intersect into is isnull "
            "join lambda lateral leading left like limit map natural not notnull null "
            "offset on only or order outer overlaps pivot pivot_longer pivot_wider placing "
            "positional primary qualify references returning right select semi show "
            "similar some struct summarize symmetric table tablesample then to trailing "
            "true try_cast tuple union unique unpack unpivot using variadic verbose when "
            "where window with "
        ).split()
    )
