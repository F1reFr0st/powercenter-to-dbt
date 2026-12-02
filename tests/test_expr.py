"""Expression language (SPEC §3.4): parser, renderer and expression-level conversion rules.

Wherever possible the rendered SQL is executed in DuckDB and the *value* is compared, so the
tests do not depend on how the renderer spells or parenthesises its output.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

import pytest

from helpers import (
    WIDGET_PORTS,
    WIDGET_TABLES,
    Col,
    Table,
    describe,
    eval_sql,
    inp,
    io,
    issues_matching,
    linear_folder,
    out,
    run_model,
    transformation,
)
from pc2dbt.convert import convert
from pc2dbt.dialect import DuckDBDialect
from pc2dbt.expr import (
    Binary,
    Call,
    ExprError,
    Name,
    Number,
    Param,
    Star,
    String,
    Unary,
    parse,
    referenced_names,
    render,
)
from pc2dbt.parser import parse_string

D = "timestamp '2024-03-05 14:30:45'"  # a Tuesday afternoon, used as the date port value


def sql_of(text: str, env: dict[str, str] | None = None, issues: list | None = None) -> str:
    return render(parse(text), env or {}, DuckDBDialect(), issues)


def ev(text: str, env: dict[str, str] | None = None, issues: list | None = None):
    """Parse, render and evaluate a PowerCenter expression; env values are SQL literals."""
    return eval_sql(sql_of(text, env, issues))


def same(actual, expected) -> bool:
    """Value equality that is tolerant to int/float/Decimal and date/datetime differences."""
    if expected is None or actual is None:
        return actual is None and expected is None
    if isinstance(expected, bool) or isinstance(actual, bool):
        return bool(actual) is bool(expected)
    if isinstance(expected, int | float | Decimal):
        return float(actual) == pytest.approx(float(expected))
    if isinstance(expected, datetime):
        if isinstance(actual, date) and not isinstance(actual, datetime):
            actual = datetime(actual.year, actual.month, actual.day)
        return actual == expected
    return actual == expected


def levels(issues: list) -> list[str]:
    return [i.level for i in issues]


def has(issues: list, code: str, level: str) -> bool:
    """An issue with this fixed code (§2.1) exists and has the documented level."""
    return bool(issues_matching(issues, level=level, code=code))


# --------------------------------------------------------------------------------------
# AST shape
# --------------------------------------------------------------------------------------


def test_ast_multiplication_binds_tighter_than_addition():
    node = parse("1 + 2 * 3")
    assert isinstance(node, Binary) and node.op == "+"
    assert isinstance(node.left, Number)
    assert isinstance(node.right, Binary) and node.right.op == "*"


def test_ast_and_binds_tighter_than_or_and_keywords_are_upper_cased():
    node = parse("a and b or c")
    assert isinstance(node, Binary) and node.op == "OR"
    assert isinstance(node.left, Binary) and node.left.op == "AND"
    assert isinstance(node.right, Name)


def test_ast_concat_binds_looser_than_addition_and_tighter_than_comparison():
    node = parse("a || b + 1 = c")
    assert isinstance(node, Binary) and node.op == "="
    assert isinstance(node.left, Binary) and node.left.op == "||"
    assert isinstance(node.left.right, Binary) and node.left.right.op == "+"


def test_ast_not_is_unary_over_a_comparison():
    node = parse("Not a = 1")
    assert isinstance(node, Unary) and node.op == "NOT"
    assert isinstance(node.operand, Binary) and node.operand.op == "="


def test_ast_unary_minus():
    node = parse("-a")
    assert isinstance(node, Unary) and node.op == "-"
    assert isinstance(node.operand, Name)


def test_ast_subtraction_is_left_associative():
    node = parse("a - b - c")
    assert isinstance(node, Binary) and node.op == "-"
    assert isinstance(node.left, Binary) and node.left.op == "-"
    assert isinstance(node.right, Name)


@pytest.mark.parametrize("op", ["!=", "<>", "^="])
def test_ast_all_not_equal_spellings_normalise(op):
    node = parse(f"a {op} b")
    assert isinstance(node, Binary) and node.op == "<>"


@pytest.mark.parametrize("op", ["=", "<", "<=", ">", ">="])
def test_ast_comparison_operators(op):
    node = parse(f"a {op} b")
    assert isinstance(node, Binary) and node.op == op


def test_ast_call_with_mixed_argument_kinds():
    node = parse("iif(flag, 1.5, 'x')")
    assert isinstance(node, Call)
    assert node.name == "IIF"  # §2.1: Call.name is upper-case
    assert [type(a) for a in node.args] == [Name, Number, String]


def test_ast_count_star():
    node = parse("COUNT(*)")
    assert isinstance(node, Call) and node.name == "COUNT"
    assert len(node.args) == 1 and isinstance(node.args[0], Star)


def test_ast_mapping_parameter():
    assert isinstance(parse("$$Cutoff_Dt"), Param)
    assert parse("$$CUTOFF_DT").name == "$$CUTOFF_DT"  # §2.1: the prefix is kept
    node = parse("MADE_ON >= $$CUTOFF_DT")
    assert isinstance(node, Binary) and isinstance(node.right, Param)


def test_ast_parentheses_override_precedence():
    node = parse("(1 + 2) * 3")
    assert isinstance(node, Binary) and node.op == "*"
    assert isinstance(node.left, Binary) and node.left.op == "+"


# --------------------------------------------------------------------------------------
# Precedence, associativity, literals — by value
# --------------------------------------------------------------------------------------

ARITHMETIC = [
    ("1 + 2 * 3", 7),
    ("(1 + 2) * 3", 9),
    ("2 * 3 + 4", 10),
    ("10 - 4 - 3", 3),  # left associative
    ("10 - (4 - 3)", 9),  # the renderer must keep the parentheses
    ("24 / 4 / 2", 3),
    ("24 / (4 / 2)", 12),
    ("2 * (3 + 4) * 5", 70),
    ("2 + 7 % 4", 5),  # % has the precedence of * and /
    ("-3 + 5", 2),
    ("-(3 + 5)", -8),
    ("2 * -3", -6),
    ("2 - -3", 5),  # with a space this is not a comment
    ("10 / 4", 2.5),  # PowerCenter division is not integer division
    ("1.5 + 0.25", 1.75),
    ("100", 100),
    ("((7))", 7),
]


@pytest.mark.parametrize(("text", "expected"), ARITHMETIC)
def test_arithmetic(text, expected):
    assert same(ev(text), expected)


BOOLEAN = [
    ("1 = 1", True),
    ("1 = 2", False),
    ("1 != 2", True),
    ("1 <> 2", True),
    ("1 ^= 2", True),
    ("2 ^= 2", False),
    ("1 < 2", True),
    ("2 <= 2", True),
    ("3 > 2", True),
    ("2 >= 3", False),
    ("1 + 2 = 3", True),  # arithmetic binds tighter than comparison
    ("2 * 3 > 5", True),
    # AND binds tighter than OR: true OR (true AND false) = true; the other reading gives false
    ("1 = 1 OR 1 = 1 AND 1 = 2", True),
    ("(1 = 1 OR 1 = 1) AND 1 = 2", False),
    # NOT binds tighter than AND/OR
    ("NOT 1 = 1 OR 1 = 1", True),
    ("NOT (1 = 1 OR 1 = 1)", False),
    ("NOT 1 = 2 AND 1 = 2", False),
    ("NOT (1 = 2 AND 1 = 2)", True),
    ("NOT NOT 1 = 1", True),
    # || binds tighter than comparison
    ("'a' || 'b' = 'ab'", True),
    ("'x' = 'x' AND 'y' != 'z'", True),
]


@pytest.mark.parametrize(("text", "expected"), BOOLEAN)
def test_boolean(text, expected):
    assert same(ev(text), expected)


STRINGS = [
    ("'abc'", "abc"),
    ("''", ""),
    ("'it''s'", "it's"),  # '' is an escaped quote
    ("''''", "'"),
    ("'a''b''c'", "a'b'c"),
    ("'-- not a comment'", "-- not a comment"),
    ("'// not a comment'", "// not a comment"),
    ("'QTY'", "QTY"),  # a string is not a port reference
    ("'a' || 'b' || 'c'", "abc"),
    ("'50% (off), really'", "50% (off), really"),
]


@pytest.mark.parametrize(("text", "expected"), STRINGS)
def test_string_literals(text, expected):
    assert ev(text) == expected


COMMENTS = [
    ("1 + 2 -- trailing comment", 3),
    ("1 + 2 // trailing comment", 3),
    ("1 -- first\n + 2 -- second\n + 3", 6),
    ("1 // first\r\n + 2", 3),
    ("-- leading comment\n4 * 2", 8),
    ("// leading comment\r\n4 * 2", 8),
    ("IIF(1 = 1, -- pick this\n 10,\n 20) // done", 10),
]


@pytest.mark.parametrize(("text", "expected"), COMMENTS)
def test_comments_run_to_end_of_line(text, expected):
    assert same(ev(text), expected)


def test_whitespace_includes_crlf_and_tabs():
    text = "IIF(1 = 2,\r\n\t\t10,\r\n\t\t20)\r\n"
    assert same(ev(text), 20)


@pytest.mark.parametrize("text", ["iif(1 = 1, 2, 3)", "IIF(1 = 1, 2, 3)", "Iif(1 = 1, 2, 3)"])
def test_function_names_are_case_insensitive(text):
    assert same(ev(text), 2)


@pytest.mark.parametrize(
    "text", ["1 = 1 and not 1 = 2", "1 = 1 AND NOT 1 = 2", "1 = 1 And Not 1 = 2", "1 = 2 or 1 = 1"]
)
def test_keywords_are_case_insensitive(text):
    assert ev(text) is True


# --------------------------------------------------------------------------------------
# Names and env
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "env"),
    [
        ("QTY + 1", {"QTY": "5"}),
        ("qty + 1", {"QTY": "5"}),
        ("QTY + 1", {"qty": "5"}),
        ("Qty + 1", {"qTY": "5"}),
    ],
)
def test_env_lookup_is_case_insensitive(text, env):
    assert same(ev(text, env), 6)


def test_env_value_is_inserted_as_sql_text():
    # the env value is arbitrary SQL, here a qualified column of an inline relation
    sql = sql_of("QTY * UNIT_PRICE", {"QTY": "t.q", "UNIT_PRICE": "t.p"})
    assert same(eval_sql(sql, "from (select 3 as q, 2.5 as p) as t"), 7.5)


def test_env_value_that_is_an_expression_keeps_its_meaning():
    # A variable port is inlined as its expression (§3.5). If the caller passes it
    # parenthesised the result must be (1 + 2) * 3.
    assert same(ev("V * 3", {"V": "(1 + 2)"}), 9)


def test_names_may_contain_underscores_and_digits():
    assert same(ev("v_TOTAL_2 + IN_QTY1", {"v_TOTAL_2": "10", "IN_QTY1": "1"}), 11)


@pytest.mark.parametrize("text", ["QTY + 1", "IIF(QTY > 0, 1, 0)", "NOT ISNULL(QTY)", "-QTY"])
def test_name_missing_from_env_raises(text):
    with pytest.raises(ExprError):
        sql_of(text, {"OTHER": "1"})


def test_referenced_names_keep_original_case():
    node = parse("IIF(Qty > 0 AND NOT ISNULL(v_Total), UNIT_PRICE * 2, in_fallback || 'LABEL')")
    assert referenced_names(node) == {"Qty", "v_Total", "UNIT_PRICE", "in_fallback"}


def test_referenced_names_of_constants_is_empty():
    assert referenced_names(parse("IIF(1 = 1, 'a', 'b')")) == set()
    assert referenced_names(parse("COUNT(*)")) == set()


def test_referenced_names_excludes_mapping_parameters():
    # §2.1: referenced_names excludes $$ parameters
    assert referenced_names(parse("MADE_ON >= $$CUTOFF_DT")) == {"MADE_ON"}


def test_referenced_names_finds_names_at_any_depth():
    node = parse("DECODE(A, 1, LTRIM(RTRIM(B)), -C)")
    assert referenced_names(node) == {"A", "B", "C"}


# --------------------------------------------------------------------------------------
# Syntax errors
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "1 +",
        "(1 + 2",
        "1 + 2)",
        "IIF(1, 2",
        "IIF(1,,2)",
        "'unterminated",
        "1 2",
        "a b",
        "AND 1",
        "a = = b",
        "1 =",
        "NOT",
        "a ? b",
        "a # b",
        "1 + 2 3",
    ],
)
def test_syntax_error_raises_expr_error(text):
    with pytest.raises(ExprError):
        parse(text)


# --------------------------------------------------------------------------------------
# Functions — every row of the §3.4 table
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("IIF(1 = 1, 'yes', 'no')", "yes"),
        ("IIF(1 = 2, 'yes', 'no')", "no"),
        ("IIF(X > 2, X * 10, X)", 50),
        ("IIF(ISNULL(N), 0, N)", 0),
        ("IIF(N > 2, 'big', 'other')", "other"),  # NULL condition takes the else branch
    ],
)
def test_iif(text, expected):
    assert same(ev(text, {"X": "5", "N": "cast(null as integer)"}), expected)


@pytest.mark.parametrize(("x", "expected"), [(5, "high"), (2, "mid"), (0, "low")])
def test_nested_iif_in_else_branch_is_flattened_into_one_case(x, expected):
    sql = sql_of("IIF(X > 3, 'high', IIF(X > 1, 'mid', 'low'))", {"X": str(x)})
    assert eval_sql(sql) == expected
    assert len(re.findall(r"\bcase\b", sql.lower())) == 1, sql
    assert len(re.findall(r"\bwhen\b", sql.lower())) == 2, sql
    assert len(re.findall(r"\bend\b", sql.lower())) == 1, sql


@pytest.mark.parametrize(("x", "expected"), [(9, "a"), (7, "b"), (5, "c"), (1, "d")])
def test_three_level_iif_chain_is_one_case(x, expected):
    sql = sql_of("IIF(X > 8, 'a', IIF(X > 6, 'b', IIF(X > 4, 'c', 'd')))", {"X": str(x)})
    assert eval_sql(sql) == expected
    assert len(re.findall(r"\bcase\b", sql.lower())) == 1, sql


@pytest.mark.parametrize(("x", "expected"), [(5, "big-odd"), (4, "big-even"), (1, "small")])
def test_iif_nested_in_then_branch_still_evaluates(x, expected):
    text = "IIF(X > 3, IIF(X % 2 = 1, 'big-odd', 'big-even'), 'small')"
    assert ev(text, {"X": str(x)}) == expected


def test_two_argument_iif_gives_null_and_a_warning():
    issues: list = []
    assert ev("IIF(1 = 2, 5)", {}, issues) is None
    assert has(issues, "IIF_NO_ELSE", "warning"), describe(issues)


def test_two_argument_iif_true_branch():
    issues: list = []
    assert same(ev("IIF(1 = 1, 5)", {}, issues), 5)
    assert has(issues, "IIF_NO_ELSE", "warning")


def test_three_argument_iif_raises_no_issue():
    issues: list = []
    ev("IIF(1 = 1, 5, 6)", {}, issues)
    assert issues == []


def test_render_without_issue_list_does_not_fail():
    assert same(ev("IIF(1 = 1, 5)"), 5)
    assert ev("'a' || 'b'") == "ab"


@pytest.mark.parametrize(
    ("x", "expected"),
    [("1", "one"), ("2", "two"), ("9", "many"), ("cast(null as integer)", "many")],
)
def test_decode_with_default(x, expected):
    assert ev("DECODE(X, 1, 'one', 2, 'two', 'many')", {"X": x}) == expected


def test_decode_on_strings():
    assert same(ev("DECODE(S, 'a', 10, 'b', 20, 0)", {"S": "'b'"}), 20)


def test_decode_without_default_gives_null_when_nothing_matches():
    # §2.1: DECODE without a default -> else null
    assert ev("DECODE(X, 1, 'one', 2, 'two')", {"X": "9"}) is None
    assert ev("DECODE(X, 1, 'one', 2, 'two')", {"X": "2"}) == "two"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ISNULL(N)", True),
        ("ISNULL(X)", False),
        ("NOT ISNULL(N)", False),
        ("NOT ISNULL(X)", True),
        ("ISNULL(N) AND X = 5", True),
        ("NVL(N, 7)", 7),
        ("NVL(X, 7)", 5),
        ("NVL(N, X) + 1", 6),
    ],
)
def test_isnull_and_nvl(text, expected):
    assert same(ev(text, {"X": "5", "N": "cast(null as integer)"}), expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("LTRIM('  ab ')", "ab "),
        ("RTRIM('  ab ')", "  ab"),
        ("LTRIM(RTRIM('  ab '))", "ab"),
        ("UPPER('aBc')", "ABC"),
        ("LOWER('aBc')", "abc"),
        ("LENGTH('abcd')", 4),
        ("SUBSTR('abcdef', 2, 3)", "bcd"),
        ("SUBSTR('abcdef', 3)", "cdef"),
        ("ROUND(2.567, 2)", 2.57),
        ("ROUND(2.4)", 2),
        ("ABS(-3)", 3),
        ("ABS(3 - 10)", 7),
        ("CONCAT('ab', 'cd')", "abcd"),
        ("upper(S) || '!'", "HEY!"),
    ],
)
def test_same_name_functions(text, expected):
    assert same(ev(text, {"S": "'hey'"}), expected)


@pytest.mark.parametrize(
    ("text", "expected", "python_type"),
    [
        ("TO_INTEGER('42')", 42, int),
        ("TO_BIGINT('9000000000')", 9_000_000_000, int),
        ("TO_DECIMAL('1.5')", 1.5, Decimal),
        ("TO_FLOAT('1.5')", 1.5, float),
        ("TO_INTEGER(S) + 1", 8, int),
    ],
)
def test_conversion_functions_are_casts(text, expected, python_type):
    sql = sql_of(text, {"S": "'7'"})
    value = eval_sql(sql)
    assert same(value, expected)
    assert isinstance(value, python_type)
    assert "cast(" in sql.lower()


def test_to_char_with_one_argument_is_a_cast_to_varchar():
    assert ev("TO_CHAR(42)") == "42"
    assert ev("TO_CHAR(X) || 'x'", {"X": "7"}) == "7x"


# --- dates ---------------------------------------------------------------------------

FORMAT_TOKENS = [
    ("YYYY", "%Y", "2024"),
    ("MM", "%m", "03"),
    ("MON", "%b", "Mar"),
    ("DD", "%d", "05"),
    ("HH24", "%H", "14"),
    ("HH", "%I", "02"),
    ("HH12", "%I", "02"),
    ("MI", "%M", "30"),
    ("SS", "%S", "45"),
    ("YY", "%y", "24"),
    ("RR", "%y", "24"),
]


@pytest.mark.parametrize(("token", "strftime_token", "expected"), FORMAT_TOKENS)
def test_to_char_translates_each_format_token(token, strftime_token, expected):
    sql = sql_of(f"TO_CHAR(D, '{token}')", {"D": D})
    assert strftime_token in sql
    assert "strftime" in sql.lower()
    assert eval_sql(sql) == expected


def test_to_char_combined_format_keeps_separators():
    assert ev("TO_CHAR(D, 'YYYY-MM-DD HH24:MI:SS')", {"D": D}) == "2024-03-05 14:30:45"
    assert ev("TO_CHAR(D, 'DD/MM/YYYY')", {"D": D}) == "05/03/2024"
    assert ev("TO_CHAR(D, 'DD-MON-YYYY')", {"D": D}) == "05-Mar-2024"
    assert ev("TO_CHAR(D, 'YYYYMMDD')", {"D": D}) == "20240305"


def test_four_digit_year_formats_raise_no_warning_or_error():
    issues: list = []
    ev("TO_CHAR(D, 'YYYY-MM-DD HH24:MI:SS')", {"D": D}, issues)
    assert not issues_matching(issues, level="warning"), describe(issues)
    assert not issues_matching(issues, level="error"), describe(issues)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("TO_DATE('2024-03-05', 'YYYY-MM-DD')", datetime(2024, 3, 5)),
        ("TO_DATE('05/03/2024 14:30', 'DD/MM/YYYY HH24:MI')", datetime(2024, 3, 5, 14, 30)),
        ("TO_DATE('20240305143045', 'YYYYMMDDHH24MISS')", datetime(2024, 3, 5, 14, 30, 45)),
        ("TO_DATE(S, 'DD-MON-YYYY')", datetime(2024, 3, 5)),
    ],
)
def test_to_date(text, expected):
    sql = sql_of(text, {"S": "'05-Mar-2024'"})
    assert "strptime" in sql.lower()
    assert same(eval_sql(sql), expected)


@pytest.mark.parametrize("token", ["YY", "RR"])
def test_two_digit_year_raises_a_warning(token):
    issues: list = []
    assert ev(f"TO_CHAR(D, 'DD-MM-{token}')", {"D": D}, issues) == "05-03-24"
    assert has(issues, "TWO_DIGIT_YEAR", "warning"), describe(issues)


def test_two_digit_year_round_trip_truncates_to_the_day():
    issues: list = []
    value = ev("TO_DATE(TO_CHAR(D, 'DD-MM-YY'), 'DD-MM-YY')", {"D": D}, issues)
    assert same(value, datetime(2024, 3, 5))
    assert has(issues, "TWO_DIGIT_YEAR", "warning")


@pytest.mark.parametrize(
    "text", ["TO_CHAR(D, 'YYYY-WW')", "TO_DATE('2024-065', 'YYYY-DDD')", "TO_CHAR(D, 'J')"]
)
def test_unknown_format_token_is_an_error_issue(text):
    issues: list = []
    sql_of(text, {"D": D}, issues)  # must not raise: the output stays parseable
    assert has(issues, "DATE_FORMAT_UNKNOWN", "error"), describe(issues)


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("DD", datetime(2024, 3, 5)),
        ("MM", datetime(2024, 3, 1)),
        ("YYYY", datetime(2024, 1, 1)),
    ],
)
def test_trunc_with_format_is_date_trunc(fmt, expected):
    sql = sql_of(f"TRUNC(D, '{fmt}')", {"D": D})
    assert "date_trunc" in sql.lower()
    assert same(eval_sql(sql), expected)


@pytest.mark.parametrize(
    ("fmt", "d1", "d2", "expected"),
    [
        # date_diff(unit, d2, d1): positive when d1 is later, counted in unit boundaries
        ("DD", "2024-03-10 08:00:00", "2024-03-05 14:30:00", 5),
        ("DD", "2024-03-05 14:30:00", "2024-03-10 08:00:00", -5),
        ("DD", "2024-03-06 00:10:00", "2024-03-05 23:50:00", 1),  # 20 minutes, one boundary
        ("MM", "2024-05-01 00:00:00", "2024-03-05 00:00:00", 2),
        ("YYYY", "2026-01-01 00:00:00", "2024-12-31 00:00:00", 2),
    ],
)
def test_date_diff_argument_order_and_units(fmt, d1, d2, expected):
    issues: list = []
    env = {"D1": f"timestamp '{d1}'", "D2": f"timestamp '{d2}'"}
    sql = sql_of(f"DATE_DIFF(D1, D2, '{fmt}')", env, issues)
    assert "date_diff" in sql.lower()
    assert same(eval_sql(sql), expected)
    # PowerCenter returns a fraction, DuckDB whole boundaries: must be reported
    assert has(issues, "DATE_DIFF_SEMANTICS", "info"), describe(issues)


def test_trunc_inside_a_date_function_is_treated_as_a_date():
    # Neither argument type is known to render(); the enclosing DATE_DIFF decides (§3.4).
    # trunc(<timestamp>) does not exist in DuckDB, so this only runs if date_trunc is used.
    issues: list = []
    env = {"A": "timestamp '2024-03-10 01:00:00'", "B": "timestamp '2024-03-08 23:00:00'"}
    sql = sql_of("DATE_DIFF(TRUNC(A), TRUNC(B), 'DD')", env, issues)
    assert sql.lower().count("date_trunc") == 2
    assert same(eval_sql(sql), 2)
    assert not issues_matching(issues, level="warning"), describe(issues)
    assert not issues_matching(issues, level="error"), describe(issues)


def test_trunc_of_an_expression_of_unknown_type_warns():
    issues: list = []
    sql_of("TRUNC(X * 2)", {"X": "1.7"}, issues)
    assert has(issues, "TRUNC_TYPE_UNKNOWN", "warning"), describe(issues)


@pytest.mark.parametrize("name", ["SYSDATE", "sysdate", "SESSSTARTTIME"])
def test_sysdate_and_sessstarttime(name):
    issues: list = []
    sql = sql_of(name, {}, issues)  # not a port: needs no env entry
    assert "current_timestamp" in sql.lower()
    assert has(issues, "NON_DETERMINISTIC", "warning"), describe(issues)
    assert eval_sql(sql) is not None


def test_sysdate_is_not_a_referenced_port():
    # §2.1: SYSDATE and SESSSTARTTIME are keywords, not ports
    assert referenced_names(parse("IIF(MADE_ON < SYSDATE, 1, 0)")) == {"MADE_ON"}


# --- aggregates ----------------------------------------------------------------------

VALUES = "from (values (1), (2), (null), (5)) as t(v)"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SUM(V)", 8),
        ("COUNT(V)", 3),  # NULLs are not counted
        ("COUNT(*)", 4),
        ("count(*)", 4),
        ("MIN(V)", 1),
        ("MAX(V)", 5),
        ("AVG(V)", 8 / 3),
        ("SUM(V * 2)", 16),
        ("SUM(IIF(V > 1, 1, 0))", 2),
        ("MAX(V) - MIN(V)", 4),
    ],
)
def test_aggregate_functions(text, expected):
    sql = sql_of(text, {"V": "v"})
    assert same(eval_sql(sql, VALUES), expected)


# --- concat, division, unknown functions ---------------------------------------------


def test_concat_operator_raises_an_info():
    issues: list = []
    assert ev("'a' || S", {"S": "'b'"}, issues) == "ab"
    # PowerCenter treats NULL as '' in ||, SQL gives NULL: reported, not hidden
    assert has(issues, "CONCAT_NULL", "info"), describe(issues)
    assert not issues_matching(issues, level="error")


def test_unknown_function_is_emitted_verbatim_with_an_error():
    issues: list = []
    sql = sql_of("FROBNICATE(X, 1)", {"X": "5"}, issues)  # must not raise
    assert re.sub(r"\s+", "", sql).lower() == "frobnicate(5,1)"
    errors = issues_matching(issues, level="error", code="UNKNOWN_FUNCTION")
    assert errors, describe(issues)
    assert any("frobnicate" in e.message.lower() for e in errors), describe(issues)


def test_unknown_function_nested_in_a_known_one_still_renders():
    issues: list = []
    sql = sql_of("IIF(X > 1, REG_EXTRACT(S, 'a'), 'n')", {"X": "5", "S": "'s'"}, issues)
    assert "reg_extract(" in sql.lower()
    assert issues_matching(issues, level="error", code="UNKNOWN_FUNCTION")


def test_known_functions_raise_no_error():
    issues: list = []
    sql_of("UPPER(LTRIM(RTRIM(S)))", {"S": "'x'"}, issues)
    assert issues == []


# --------------------------------------------------------------------------------------
# Expression rules that need mapping context: $$ parameters, TRUNC by port type, division
# --------------------------------------------------------------------------------------


def convert_xml(xml: str):
    return convert(parse_string(xml))


def only_model(result):
    assert len(result.models) == 1, [m.name for m in result.models]
    return result.models[0]


def filter_step(condition: str):
    return transformation("FIL_WIDGETS", "Filter", WIDGET_PORTS, {"Filter Condition": condition})


def test_date_parameter_becomes_a_dbt_var_with_iso_default():
    xml = linear_folder(
        [filter_step("MADE_ON >= $$CUTOFF_DT")],
        variables=[("$$CUTOFF_DT", "date/time", "01/01/2024 00:00:00")],
    )
    result = convert_xml(xml)
    model = only_model(result)
    assert not issues_matching(result.issues, level="error"), describe(result.issues)
    # W4 was made on 2023-12-31, W3 has no date (NULL comparison drops the row)
    assert run_model(model.sql, WIDGET_TABLES).column("widget_id") == ["W1", "W2"]
    assert re.search(r"\{\{\s*var\(\s*[\"']cutoff_dt[\"']", model.sql), model.sql
    # default: the mapping variable's value, MM/DD/YYYY normalised to ISO
    assert list(result.variables) == ["cutoff_dt"]
    assert result.variables["cutoff_dt"].startswith("2024-01-01")


def test_date_parameter_can_be_overridden_through_the_var():
    xml = linear_folder(
        [filter_step("MADE_ON >= $$CUTOFF_DT")],
        variables=[("$$CUTOFF_DT", "date/time", "01/01/2024 00:00:00")],
    )
    model = only_model(convert_xml(xml))
    rows = run_model(model.sql, WIDGET_TABLES, variables={"cutoff_dt": "2024-03-06"})
    assert rows.column("widget_id") == ["W2"]


def test_date_parameter_default_is_month_first():
    # 02/03/2024 is the 3rd of February in PowerCenter's MM/DD/YYYY, not the 2nd of March.
    xml = linear_folder(
        [
            transformation(
                "EXP_PARAM",
                "Expression",
                [io("WIDGET_ID", "string", 20), out("CUTOFF", "$$CUTOFF_DT", "date/time", 29, 9)],
            )
        ],
        target=Table("TGT_PARAM", (Col("WIDGET_ID", "varchar2", 20), Col("CUTOFF", "date", 19))),
        variables=[("$$CUTOFF_DT", "date/time", "02/03/2024 00:00:00")],
    )
    model = only_model(convert_xml(xml))
    assert set(run_model(model.sql, WIDGET_TABLES).column("cutoff")) == {datetime(2024, 2, 3)}


def test_numeric_parameter():
    xml = linear_folder(
        [filter_step("QTY >= $$MIN_QTY")], variables=[("$$MIN_QTY", "decimal", "2")]
    )
    result = convert_xml(xml)
    model = only_model(result)
    assert run_model(model.sql, WIDGET_TABLES).column("widget_id") == ["W1", "W3"]
    assert result.variables == {"min_qty": "2"}
    rows = run_model(model.sql, WIDGET_TABLES, variables={"min_qty": "5"})
    assert rows.column("widget_id") == ["W1"]


def test_string_parameter():
    xml = linear_folder(
        [filter_step("LABEL = $$WANTED_LABEL")], variables=[("$$WANTED_LABEL", "string", "nut")]
    )
    result = convert_xml(xml)
    assert run_model(only_model(result).sql, WIDGET_TABLES).column("widget_id") == ["W2"]
    assert result.variables == {"wanted_label": "nut"}


def test_mapping_without_parameters_has_no_variables():
    result = convert_xml(linear_folder([filter_step("QTY > 0")]))
    assert result.variables == {}


def test_trunc_uses_the_port_datatype_of_a_plain_port():
    exp = transformation(
        "EXP_TRUNC",
        "Expression",
        [
            io("WIDGET_ID", "string", 20),
            inp("UNIT_PRICE", "decimal", 12, 2),
            inp("MADE_ON", "date/time", 29, 9),
            out("PRICE_WHOLE", "TRUNC(UNIT_PRICE)", "decimal", 12, 0),
            out("MADE_DAY", "TRUNC(MADE_ON)", "date/time", 29, 9),
            out("CUTOFF_DAY", "TRUNC($$CUTOFF_DT)", "date/time", 29, 9),
        ],
    )
    target = Table(
        "TGT_TRUNC",
        (
            Col("WIDGET_ID", "varchar2", 20),
            Col("PRICE_WHOLE", "number(p,s)", 12, 0),
            Col("MADE_DAY", "date", 19),
            Col("CUTOFF_DAY", "date", 19),
        ),
    )
    xml = linear_folder(
        [exp], target=target, variables=[("$$CUTOFF_DT", "date/time", "06/15/2024 10:20:30")]
    )
    result = convert_xml(xml)
    rows = run_model(only_model(result).sql, WIDGET_TABLES).rows
    cutoff = datetime(2024, 6, 15)
    assert rows == [
        ("W1", 2, datetime(2024, 3, 5), cutoff),  # 2.50 -> 2, 14:30 -> midnight
        ("W2", 1, datetime(2024, 3, 6), cutoff),
        ("W3", None, None, cutoff),
        ("W4", 10, datetime(2023, 12, 31), cutoff),
    ]
    # the types were known, so there is nothing to warn about for TRUNC
    assert not issues_matching(result.issues, code="TRUNC_TYPE_UNKNOWN"), describe(result.issues)
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def division_folder(expressions: dict[str, str]) -> str:
    ports = [io("WIDGET_ID", "string", 20), inp("QTY", "decimal", 10, 0)]
    ports += [out(name, text, "decimal", 18, 4) for name, text in expressions.items()]
    cols = [Col("WIDGET_ID", "varchar2", 20)]
    cols += [Col(name, "number(p,s)", 18, 4) for name in expressions]
    return linear_folder(
        [transformation("EXP_RATIO", "Expression", ports)], target=Table("TGT_RATIO", tuple(cols))
    )


def test_division_is_emitted_as_is_and_reported_once_per_model():
    # §3.4: one DIVISION_BY_ZERO info per model that contains a division.
    result = convert_xml(division_folder({"HALF": "QTY / 2", "PER_FOUR": "QTY / 4"}))
    rows = run_model(only_model(result).sql, WIDGET_TABLES).rows
    assert rows == [("W1", 2.5, 1.25), ("W2", None, None), ("W3", 1, 0.5), ("W4", 0, 0)]
    # two divisions in the model, one note
    notes = issues_matching(result.issues, level="info", code="DIVISION_BY_ZERO")
    assert len(notes) == 1, describe(result.issues)


def test_division_by_zero_is_not_emulated_only_reported():
    # §3.4: PowerCenter rejects the row; DuckDB keeps it with `inf` (or NULL, depending on
    # ieee_floating_point_ops). The converter emits `/` as is and reports DIVISION_BY_ZERO.
    # W4 has QTY 0. The target column is a double so that `inf` can be stored.
    ports = [
        io("WIDGET_ID", "string", 20),
        inp("QTY", "decimal", 10, 0),
        out("INVERSE", "100 / QTY", "double", 15, 0),
    ]
    target = Table("TGT_INVERSE", (Col("WIDGET_ID", "varchar2", 20), Col("INVERSE", "double", 15)))
    xml = linear_folder([transformation("EXP_RATIO", "Expression", ports)], target=target)
    result = convert_xml(xml)
    model = only_model(result)
    assert "nullif" not in model.sql.lower()  # emitted as is
    rows = run_model(model.sql, WIDGET_TABLES).rows
    assert [r[0] for r in rows] == ["W1", "W2", "W3", "W4"]  # the row is kept
    assert rows[:3] == [("W1", 20), ("W2", None), ("W3", 50)]
    assert rows[3][1] is None or rows[3][1] == float("inf")
    assert len(issues_matching(result.issues, level="info", code="DIVISION_BY_ZERO")) == 1
    assert not issues_matching(result.issues, level="error"), describe(result.issues)


def test_no_division_note_without_a_division():
    result = convert_xml(division_folder({"TWICE": "QTY * 2"}))
    assert not issues_matching(result.issues, code="DIVISION_BY_ZERO"), describe(result.issues)


def test_unknown_function_in_a_mapping_is_an_error_issue_not_a_crash():
    xml = division_folder({"ODD": "FROBNICATE(QTY)"})
    result = convert_xml(xml)
    model = only_model(result)
    assert "frobnicate(" in model.sql.lower()
    errors = issues_matching(
        result.issues, level="error", code="UNKNOWN_FUNCTION", transformation="EXP_RATIO"
    )
    assert errors, describe(result.issues)
    assert any(str(e.port).upper() == "ODD" for e in errors), describe(result.issues)
    assert all(e.mapping == "m_SYNTH_WIDGETS" for e in errors)


def test_syntax_error_in_a_port_expression_is_an_error_issue_not_a_crash():
    # §2.1: a syntax error in a port expression never raises out of convert()
    result = convert_xml(division_folder({"BROKEN": "QTY + (", "FINE": "QTY + 1"}))
    assert issues_matching(
        result.issues, level="error", code="EXPR_ERROR", transformation="EXP_RATIO"
    ), describe(result.issues)
    assert len(result.models) == 1
