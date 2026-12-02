# pc2dbt — specification

One document: what we build (product part) and how (technical part). It is the single source of
truth for all agents. If code and spec disagree, stop and raise it — do not silently pick one.

## 1. Goal

A command-line tool that reads an Informatica PowerCenter repository export (XML) and writes a
runnable dbt project: one SQL model per PowerCenter target, plus `sources.yml`, `schema.yml`,
`dbt_project.yml` and a conversion report.

The sample input is `input/FLOWLINE_DEMO_JAFFLESHOP.xml` (3 mappings, 16 targets, Oracle).
The converter must derive everything from the XML. **No table, column or model name from the
sample may appear in `src/`.**

### In scope

- Transformation types: Source Qualifier, Expression, Filter, Joiner, Aggregator, Sorter, Router,
  Union (exported as `TYPE="Custom Transformation"` with `TEMPLATENAME="Union Transformation"`).
- Expression language: literals, port references, `$$` mapping parameters, arithmetic,
  comparison, `AND`/`OR`/`NOT`, `||`, function calls, comments.
- Local variable ports, including stateful ones (value carried from the previous row).
- Output dialect: DuckDB, behind a dialect layer.

### Out of scope (must be reported, never silently guessed)

- Lookup, Sequence Generator, Normalizer, Rank, Update Strategy, Stored Procedure, Java, SQL,
  mapplets, reusable transformations, Source Qualifier SQL override / user-defined join.
- Session/workflow level behaviour (overrides, schedules, pre/post SQL, error rows, commit
  intervals). Model order comes from `ref()` only.
- Incremental loads. Every target becomes `materialized='table'` (the sample truncates each
  target before load).

### Done means

1. `pc2dbt convert input/FLOWLINE_DEMO_JAFFLESHOP.xml --out dbt_project` produces 16 models.
2. `dbt build` on DuckDB succeeds for all of them.
3. Anything the converter could not translate faithfully is listed in the conversion report with
   mapping, transformation, port and reason. With `--strict` any `error`-level item gives exit code 1.
4. Unit tests cover each transformation type and the expression translator on small synthetic
   XML fixtures whose names differ from the sample.

## 2. Architecture

```
XML ──parser──▶ Folder (model.py) ──graph──▶ per-target lineage ──transforms + expr──▶ ModelSql ──emit──▶ dbt project
```

| Module | Responsibility |
|---|---|
| `model.py` | Plain dataclasses. No logic beyond small lookups. |
| `parser.py` | XML → `Folder`. Tolerant: unknown tags/attributes are ignored, unknown transformation types are kept with their raw type. |
| `expr.py` | Tokenizer, recursive-descent parser → AST, AST → SQL via a `Dialect`. |
| `dialect.py` | `Dialect` base + `DuckDBDialect`: function mapping, datatype mapping, date-format mapping. |
| `graph.py` | Upstream walk from a target through `CONNECTOR`s, topological order, ordering-context propagation. |
| `transforms.py` | One CTE builder per transformation type. |
| `emit.py` | Writes files. |
| `report.py` | `Issue` collection and report rendering. |
| `cli.py` | `argparse` entry point. |

Runtime dependencies: standard library only.

### 2.1 Public API (tests are written against this — keep it stable)

```python
# pc2dbt/parser.py
def parse_file(path: str | Path) -> Folder
def parse_string(xml_text: str) -> Folder

# pc2dbt/expr.py
def parse(text: str) -> Node                      # raises ExprError on syntax errors
def render(node: Node, env: Mapping[str, str], dialect: Dialect, issues: list[Issue] | None = None) -> str
#   env maps a port/variable name (case-insensitive lookup) to the SQL text it resolves to.
#   A name missing from env raises ExprError.
def referenced_names(node: Node) -> set[str]      # port/variable names, original case
#   AST node classes: Number, String, Name, Param, Star, Call(name, args), Unary(op, operand),
#   Binary(op, left, right). Operators are stored upper-case; '!=', '<>', '^=' all normalise to '<>'.

# pc2dbt/dialect.py
class DuckDBDialect(Dialect): ...

# pc2dbt/convert.py
def convert(folder: Folder, dialect: Dialect | None = None) -> ConversionResult
#   ConversionResult.models: list[DbtModel]   (name, mapping, sql, refs, sources, columns)
#   ConversionResult.sources: list[SourceTable]
#   ConversionResult.issues: list[Issue]      (level: 'info'|'warning'|'error', code, mapping,
#                                              transformation, port, message)
#   ConversionResult.variables: dict[str, str]  dbt var name -> default

# pc2dbt/emit.py
def write_project(result: ConversionResult, out_dir: str | Path, project_name: str = "pc2dbt_output") -> None

# pc2dbt/cli.py
def main(argv: list[str] | None = None) -> int
#   pc2dbt convert XML --out DIR [--strict] [--mapping NAME ...]
```

Details fixed after stage 1 (both agents asked):

- Port helpers (`is_input`, …) are properties. `Mapping.variables` keys and `Param.name` keep the
  `$$` prefix. `Call.name` is upper-case. `referenced_names` excludes `$$` parameters and the
  keywords `NULL`, `TRUE`, `FALSE`, `SYSDATE`, `SESSSTARTTIME`, which need no `env` entry.
- `render` takes two more optional arguments: `types` (name → PowerCenter datatype, used by
  `TRUNC`) and `allow_aggregates`.
- `DECODE` without a default → `else null`.
- A syntax error in a port expression, a Source Qualifier SQL override, or any other `error`
  never raises out of `convert()`: the model is still emitted and the problem is an `Issue`.
- Issue codes are part of the API. Errors: `UNSUPPORTED_TRANSFORMATION`, `STATEFUL_VARIABLE`,
  `STATEFUL_NO_ORDERING`, `EXPR_ERROR`, `UNKNOWN_FUNCTION`, `PARAM_UNDEFINED`,
  `AGGREGATE_OUTSIDE_AGGREGATOR`, `DATE_FORMAT_UNKNOWN`, `DATE_UNIT_UNKNOWN`, `SQ_SQL_OVERRIDE`,
  `SQ_USER_JOIN`, `SQ_MULTIPLE_SOURCES`, `IDENTIFIER_COLLISION`, `JOIN_TYPE_UNKNOWN`.
  Warnings: `UNCONNECTED_INPUT`, `UNCONNECTED_TARGET_COLUMN`, `UNKNOWN_DATATYPE`,
  `SQ_SOURCE_FILTER`, `IIF_NO_ELSE`, `TRUNC_TYPE_UNKNOWN`, `TWO_DIGIT_YEAR`, `NON_DETERMINISTIC`,
  `AGG_NON_AGGREGATE_PORT`, `VAR_ASSIGNED_BEFORE_READ`, `CROSSED_CONNECTORS`.
  Info: `DIVISION_BY_ZERO`, `CONCAT_NULL`, `DATE_DIFF_SEMANTICS`, `SORTER_CASE_INSENSITIVE`,
  `LAG_FIRST_ROW`. Other codes may exist; these names are fixed.
- Added after the stage-3 review — things that used to be dropped silently:
  - `TRANSFORMATION_NOT_FOUND` (error): an instance whose transformation definition is missing
    from the export (reusable/shortcut objects). CTE is a typed-null placeholder exposing the
    columns its consumers read, so the model still parses.
  - `PORT_SCALE_NARROWING` (warning or info, see below): a decimal port, or a target column, with a smaller scale
    than a decimal port it receives a value from through a connector, or receiving a `double`.
    Also an output/variable decimal port whose expression reads a decimal port of larger scale or
    a `double` port. Intermediate port precision is **not** emulated (only the target cast
    rounds); whether PowerCenter rounds at the port depends on its high-precision setting.
    Level: `warning` only for an intermediate port narrowing a **decimal** of larger scale (the
    case that can change results). `info` when the value comes from a `double`, and for target
    columns (the target cast does round, so that narrowing is emulated). Links from source
    definitions are not checked. In expressions only ports whose value can become the result
    count (arithmetic operands, IIF/DECODE/NVL results, SUM/MIN/MAX/AVG arguments).
    A `DEFAULTVALUE` of `NULL` is a no-op and is not reported by `PORT_DEFAULT_IGNORED`.
  - `PORT_DEFAULT_IGNORED` (warning): an input or input/output port with a non-empty
    `DEFAULTVALUE` (PowerCenter substitutes it for NULL, or rejects the row for `ERROR(...)`).
    Output-port defaults are error handlers and are ignored without an issue.
  - `OUTER_JOIN_DIRECTION` (info): one per outer Joiner, naming the instance whose rows are all
    kept and the one whose unmatched rows are dropped. No heuristic — it makes the direction
    reviewable, because master/detail is easy to wire the wrong way round.
  - `JOINER_CASE_INSENSITIVE` (info): `Case Sensitive String Comparison = NO` is not emulated.
  - `ORDERING_TIES` (info): one per stateful Expression — if the Sorter keys are not unique the
    row order among ties is arbitrary in both systems, and the window functions may break ties
    differently from each other.
  - `SUBSTR_START_ZERO` (info) when the start argument is not a literal; a literal `0` is emitted
    as `1` (PowerCenter treats 0 as 1). `CONCAT(a, b)` is emitted as `concat(a, b)` with
    `CONCAT_NULL` info (PowerCenter returns NULL only if both are NULL).
- Identifiers: every DuckDB reserved or type/join keyword must be quoted, including `left`,
  `right`, `full`, `inner`, `outer`, `join`, `cross`, `natural`, `is`, `like`, `ilike`,
  `similar`, `overlaps`, `isnull`, `notnull`, `binary`, `collation`, `freeze`, `verbose`,
  `authorization`, `semi`, `anti`, `asof`, `glob`, `positional`, `tablesample`, `concurrently`.

### 2.2 Data model (`model.py`)

- `Folder(name, database_type, sources: dict[str, Table], targets: dict[str, Table], mappings: dict[str, Mapping])`
- `Table(name, owner, columns: list[Column])`, `Column(name, datatype, precision, scale, nullable, key_type)`
- `Mapping(name, transformations: dict[str, Transformation], instances: dict[str, Instance], connectors: list[Connector], variables: dict[str, MappingVariable])`
- `Transformation(name, type, ports: list[Port], attributes: dict[str, str], groups: list[Group], field_dependencies: list[tuple[str, str]])`
  — `ports` keep XML order; that order is the evaluation order of variable ports.
  — `type` is normalised: a Custom Transformation whose `TEMPLATENAME` is `Union Transformation` gets type `Union`.
- `Port(name, datatype, precision, scale, port_type, expression, expression_type, group, ref_field, is_sort_key, sort_direction, default_value)`
  — helpers: `is_input`, `is_output`, `is_variable`, `is_master`.
- `Group(name, type, expression, order)`
- `Instance(name, transformation_name, transformation_type, kind)` with `kind` in `SOURCE | TARGET | TRANSFORMATION`; `associated_sources: list[str]` for Source Qualifiers.
- `Connector(from_instance, from_field, to_instance, to_field)`
- `MappingVariable(name, datatype, default_value, is_param)`

Instance name and transformation name can differ (`ORDER_FINANCIALS1` → target `ORDER_FINANCIALS`,
`RAW_PRODUCTS1` → source `RAW_PRODUCTS`). Always resolve through `transformation_name`.

## 3. Conversion rules

### 3.1 Shape of a model

One model per target instance, named `lower(target table name)`. Each upstream transformation
instance becomes one CTE named `lower(instance name)`; a Router contributes one CTE per used
output group, named `<instance>__<group>`. CTEs appear in topological order. The last CTE is
`final`, followed by `select * from final`.

```sql
{{ config(materialized='table') }}

with sq_x as (
    select
        a,
        b
    from {{ source('raw', 'x') }}
),

exp_y as (
    select
        a,
        case when b > 0 then 1 else 0 end as is_positive
    from sq_x
),

final as (
    select
        cast(a as varchar) as a_id,
        cast(is_positive as decimal(1, 0)) as is_positive
    from exp_y
)

select * from final
```

- All identifiers are emitted lower-case. If lower-casing makes two names in one scope collide,
  report an `error`.
- A CTE exposes exactly the output ports of its instance, named after those ports.
- A consumer reads `FROMFIELD` of the upstream CTE; inside the consumer the value is known by
  `TOFIELD`. Expressions are rendered with an `env` that maps each input port to the upstream
  column, so no intermediate renaming subquery is needed.
- An input port with no incoming connector resolves to `null` and raises a `warning`.
- Only instances upstream of the target are included. A mapping with several targets therefore
  repeats shared upstream CTEs in each model (known limitation, see §5).

### 3.2 Sources and targets

- Source Qualifier → `select <columns> from <relation>`.
  - Relation: if the source table name equals a target table name defined anywhere in the export,
    use `{{ ref('<lower name>') }}`; otherwise `{{ source('<lower owner>', '<lower name>') }}`
    (owner falls back to the DBD name, then to `raw`).
  - `Select Distinct = YES` → `select distinct`.
  - `Source Filter` → appended as `where <text as is>` with a `warning` (it is raw source SQL).
  - `Sql Query`, `User Defined Join`, or more than one associated source → `error` (unsupported).
- Target → `final` CTE: every connected target column `cast(<upstream col> as <type>) as <column>`
  in target column order. Unconnected target columns → `cast(null as <type>)` + `warning`.
- Datatype mapping (PowerCenter/Oracle → DuckDB): `varchar2|varchar|char|nvarchar2|string|nstring|text` → `varchar`;
  `number(p,s)|decimal` → `decimal(p, s)`; `number` → `double` (PowerCenter exports an Oracle
  `NUMBER` declared without precision as `number` 15/0 and types its own ports for it as `double`;
  `decimal(15, 0)` would round away fractions); `integer|small integer` → `integer`; `bigint` → `bigint`;
  `double|float|real` → `double`; `date` → `timestamp` (an Oracle DATE carries a time part);
  `timestamp|date/time` → `timestamp`. Unknown → `varchar` + `warning`.

### 3.3 Transformations

| Type | SQL |
|---|---|
| Expression | `select <output ports> from <upstream>`. Pass-through ports are plain columns. Variable ports: see §3.5. |
| Filter | `select <ports> from <upstream> where <Filter Condition>`. A condition that evaluates to NULL drops the row in both systems. |
| Sorter | Pass-through CTE. No `order by` is emitted (SQL CTE order is not guaranteed). The sort keys are recorded as *ordering context* (§3.5). `Distinct = YES` → `select distinct`. `Case Sensitive = NO` is not emulated → `info`. |
| Aggregator | `select <group-by ports>, <aggregate outputs> from <upstream> group by <group-by ports>`. Group-by ports are those with `EXPRESSIONTYPE="GROUPBY"`. No group-by ports → one global row. An output port that is neither group-by nor an aggregate: PowerCenter returns the value of the last row in the group → emit `any_value(...)` + `warning`. |
| Joiner | Ports whose port type contains `MASTER` come from the master upstream, the rest from the detail upstream. `from <detail> as d <join> <master> as m on <Join Condition>`. Join type: `Normal Join` → `inner join`; `Master Outer Join` → keeps all **detail** rows → `left join`; `Detail Outer Join` → keeps all **master** rows → `right join`; `Full Outer Join` → `full outer join`. |
| Router | For each output group actually connected downstream: `select <group ports> from <upstream> where <group expression>`. Group ports map to input ports via `REF_FIELD`. A row can go to several groups. Default group: `where not (coalesce(c1, false) or coalesce(c2, false) ...)`. |
| Union | `select ... from <upstream of group 1> union all select ... from <upstream of group 2> ...` in group `ORDER`. Input port → output port via `FIELDDEPENDENCY`; fall back to position within the group. |
| anything else | CTE body `select * from <first upstream> -- UNSUPPORTED: <type>` and an `error`. |

Join and filter conditions are parsed with the same expression parser.

### 3.4 Expressions

Grammar (precedence low → high): `OR`, `AND`, `NOT`, comparison (`= != <> ^= < <= > >=`),
`||`, `+ -`, `* / %`, unary `-`, primary (number, `'string'` with `''` escape, name, `$$PARAM`,
`*`, call, parenthesised). Keywords and function names are case-insensitive. Comments: `--` and
`//` to end of line. Whitespace includes `\r\n`.

| PowerCenter | DuckDB |
|---|---|
| `IIF(c, a, b)` | `case when c then a else b end`; a nested `IIF` in the else branch is flattened into one `case`. `IIF(c, a)` → `else null` + `warning` (PowerCenter returns 0 or '' by type). |
| `DECODE(v, s1, r1, ..., default)` | `case when v = s1 then r1 ... else default end` |
| `ISNULL(x)` | `(x is null)` |
| `NVL(a, b)` | `coalesce(a, b)` |
| `TRUNC(x)` | date/time argument → `date_trunc('day', x)`; numeric → `trunc(x)`. Type comes from the port datatype of the argument when it is a plain port or `$$` parameter, otherwise assume date if the enclosing call is a date function, else `warning`. `TRUNC(x, fmt)` → `date_trunc(<unit>, x)`. |
| `DATE_DIFF(d1, d2, fmt)` | `date_diff(<unit>, d2, d1)` + `info`: PowerCenter returns a fractional number, DuckDB counts whole unit boundaries. |
| `TO_DATE(s, fmt)` / `TO_CHAR(d, fmt)` | `strptime(s, fmt')` / `strftime(d, fmt')` with format tokens translated (`YYYY`→`%Y`, `YY`/`RR`→`%y`, `MM`→`%m`, `MON`→`%b`, `DD`→`%d`, `HH24`→`%H`, `HH`/`HH12`→`%I`, `MI`→`%M`, `SS`→`%S`). Unknown token → `error`. Two-digit years → `warning` (century rules differ). `TO_CHAR(x)` with one argument → `cast(x as varchar)`. |
| `LTRIM RTRIM UPPER LOWER LENGTH SUBSTR ROUND ABS CONCAT` | same-name DuckDB function (`SUBSTR` → `substr`) |
| `TO_INTEGER TO_BIGINT TO_DECIMAL TO_FLOAT` | `cast(... as ...)` |
| `SYSDATE` / `SESSSTARTTIME` | `current_timestamp` + `warning` (non-deterministic) |
| `SUM COUNT MIN MAX AVG` | same; `COUNT(*)` supported. Only legal inside an Aggregator. |
| `a || b` | `a || b` + `info`: PowerCenter treats NULL as empty string in `||`, SQL returns NULL. |
| `$$NAME` | `cast('{{ var("name", "<default>") }}' as <type>)`; default taken from the mapping variable, dates normalised to ISO. |
| unknown function | emitted as `name(args)` verbatim and an `error` |

Division: `/` is emitted as is. PowerCenter raises a row error on division by zero and rejects
the row; DuckDB returns `inf` (or NULL, depending on `ieee_floating_point_ops`) and keeps it.
There is no faithful SQL equivalent of a rejected row, so this is reported, not emulated: one
`info` (`DIVISION_BY_ZERO`) per model that contains a division.

### 3.5 Variable ports and state between rows

Per row PowerCenter evaluates input ports first, then variable ports top to bottom, then output
ports. A variable port keeps its value until it is assigned again on the next row. Therefore:

- a reference to an input port is the current row's value;
- an **output** port always sees every variable's current-row value, wherever it sits in the list → inline;
- inside a **variable** port *P*, a variable defined **above** *P* has its current-row value → inline;
- inside a **variable** port *P*, a variable defined **below** *P*, or *P* itself, still holds the value from the **previous** row.

Supported stateful patterns:

1. **Previous-row value.** A reference to a later variable `V` whose own expression depends only
   on current-row values → `lag(<V's expression>) over (<ordering>)`. First row gives NULL
   (PowerCenter gives the datatype default: 0, '' or NULL) → `info`.
2. **Counter with reset.** `V = IIF(<cond>, V + <n>, <start>)` where `<cond>` does not reference
   `V` → rows are split into runs that restart whenever `<cond>` is not true:
   `grp = sum(case when <cond> then 0 else 1 end) over (<ordering> rows unbounded preceding)`,
   then `V = <start> + <n> * (row_number() over (partition by grp <ordering>) - 1)`.
   This needs two CTEs (`<instance>__state` and `<instance>`).
3. Anything else that reads a previous-row value → `error`, port emitted as `null`.

*Ordering* comes from the nearest upstream Sorter reachable through row-preserving
transformations (Expression, Filter, Sorter), with its keys traced through pass-through ports to
the current instance. If no Sorter is found or a key cannot be traced → `error`
(row order would be arbitrary) and `order by 1` is emitted so the SQL still parses.
`Null Treated Low` decides `nulls first/last`.

**Lint — assigned before read.** If a stateful-looking variable (name suggests previous value, or
its only use is a comparison against the same input port) is defined *above* the port that reads
it, it holds the current row, so the comparison is always true (or NULL). The converter still
translates the mapping literally and raises `warning` code `VAR_ASSIGNED_BEFORE_READ`. The sample
mapping contains this pattern (see §5).

**Lint — crossed connectors.** Connectors from one upstream node into one instance are *crossed*
when they form a cycle of names: `A → B`, `B → A` (a pair), or `A → B`, `B → C`, `C → A` (a
rotation), of any length ≥ 2, names compared case-insensitively. Each cycle raises one `warning`
code `CROSSED_CONNECTORS` listing its members in order. The mapping is still translated literally.

**Counter before the first reset.** A PowerCenter variable starts at its datatype default (0 for
numbers). Until `<cond>` is false for the first time the counter therefore runs `n, 2n, 3n, …`,
and only after a reset `start, start + n, …`. The simple formula above is valid when
`start = n`; otherwise the first run needs its own branch. `<n>` and `<start>` must be numeric
literals — anything else is `STATEFUL_VARIABLE`.

## 4. Output project

```
<out>/dbt_project.yml          model-paths, vars with defaults
<out>/profiles.yml             duckdb, path: <project>.duckdb
<out>/models/<mapping>/<model>.sql
<out>/models/sources.yml       one source per owner, tables used by models
<out>/models/schema.yml        models + columns; not_null test only for NOT NULL target columns
<out>/conversion_report.md     per model: transformations converted, issues
<out>/conversion_report.json   same, machine readable
```

Output must be deterministic: same input → byte-identical files.

## 5. Known pitfalls in the sample (verify, then document in README)

- `EXP_CUSTOMER_ORDER_NUM` (both marts mappings): `v_PREV_CUSTOMER_ID = CUSTOMER_ID` is defined
  above `v_ORDER_SEQUENCE = IIF(v_PREV_CUSTOMER_ID = CUSTOMER_ID, v_ORDER_SEQUENCE + 1, 1)`.
  Literal semantics: the counter never resets per customer — it is a global running number
  (resetting only where `CUSTOMER_ID` is NULL). The intent was clearly "order number per customer".
- `EXP_MARK_FIRST_CUSTOMER`: same shape; literally `IS_FIRST_CUSTOMER` is always 0 for non-null
  keys, so `UNIQUE_CUSTOMERS` sums to 0.
- Staging mapping, `STG_ORDERS` and `STG_PRODUCTS`: the dollar value (`x / 100`) is wired to the
  `*_CENTS` target column and the cents value to the plain column (found by converter-dev,
  confirmed against the connectors).
- `TO_DATE(TO_CHAR(ORDERED_AT, 'DD-MM-YY'), 'DD-MM-YY')` — two-digit year round trip.
- Several targets share upstream logic (`ORDER_FINANCIALS` feeds `CUSTOMER_360` and
  `STORE_DAILY_KPIS` inside one mapping) → repeated CTEs.
- The reference project linked in the brief (`jaffle_shop_duckdb`) has a different schema
  (customers/orders/payments). The sample follows the newer `dbt-labs/jaffle-shop`
  (orders, items, products, supplies, stores). Enriched marts have no reference at all.

## 6. Testing strategy

- `tests/test_expr.py` — parser and renderer, table-driven.
- `tests/test_parser.py` — small inline XML strings.
- `tests/test_transforms_*.py` — one synthetic mapping per transformation type; assert on the
  generated SQL **and** execute it in DuckDB against tiny inline tables, comparing rows.
  Executing is the stronger check: prefer it wherever behaviour (joins, NULLs, router default,
  stateful counters) matters.
- `tests/test_no_hardcoding.py` — no sample table/column names in `src/`; converter works on a
  fixture with unrelated names.
- `tests/test_sample.py` — converts the real XML: 16 models, deterministic output, expected issue codes.
- `tests/test_e2e_duckdb.py` (marker `e2e`) — `dbt build` of the generated project on seed data,
  comparison with reference models where they exist, invariants elsewhere.

Synthetic fixtures must use names unrelated to the sample (e.g. `SRC_WIDGETS`, `QTY`).
