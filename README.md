# pc2dbt — Informatica PowerCenter → dbt converter

Take-home exercise for the Product Engineer role. `pc2dbt` reads a PowerCenter repository export
(XML) and writes a runnable dbt project: one SQL model per PowerCenter target, with every
upstream transformation as a readable CTE, plus a conversion report that lists everything the
converter could not translate faithfully.

On the sample (`input/FLOWLINE_DEMO_JAFFLESHOP.xml`, 3 mappings, 98 transformations) it produces
16 models with 0 errors, 31 warnings and 83 informational notes; `dbt build` on DuckDB passes 16/16.

## How to run it

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12. The converter itself uses only the
standard library; dbt and DuckDB are dev dependencies used for verification.

```bash
uv sync
uv run pc2dbt convert input/FLOWLINE_DEMO_JAFFLESHOP.xml --out dbt_project   # add --strict to fail on errors
uv run pytest                      # unit + behaviour tests (SQL is executed in DuckDB)
./scripts/fetch_reference.sh       # public dbt-labs/jaffle-shop seeds + models, git-ignored
uv run pytest -m e2e               # dbt build + value comparison with the reference
uv run python scripts/compare_reference.py   # same comparison as a readable report
```

The generated project is committed in [`dbt_project/`](dbt_project) so it can be read without
running anything; start with
[`conversion_report.md`](dbt_project/conversion_report.md) and
[`models/m_FL_JS_MARTS_CORE/orders.sql`](dbt_project/models/m_FL_JS_MARTS_CORE/orders.sql).

## How it works

```
XML ─ parser ─▶ dataclasses ─ graph ─▶ lineage per target ─ transforms + expr ─▶ SQL ─ emit ─▶ dbt project
```

| Module | What it does |
|---|---|
| `parser.py`, `model.py` | XML → plain dataclasses. Keeps port order (it is the evaluation order of variable ports). |
| `graph.py` | Walks `CONNECTOR`s backwards from each target; a node is (instance, output group); carries Sorter keys downstream as "ordering context". |
| `expr.py`, `dialect.py` | Tokenizer + recursive-descent parser for the PowerCenter expression language, rendered to SQL through a dialect (DuckDB today). |
| `transforms.py` | One CTE builder per transformation type. |
| `variables.py` | Variable ports: inlining, previous-row reads (`lag`), counters with reset. |
| `lints.py` | Checks that flag suspicious mappings without changing the translation. |
| `emit.py`, `report.py`, `cli.py` | Files, conversion report, command line. |

| PowerCenter | SQL |
|---|---|
| Source Qualifier | `select … from {{ source() }}`, or `{{ ref() }}` when the table is a target elsewhere in the export |
| Expression | `select` with expressions; variable ports inlined or turned into window functions |
| Filter | `where` |
| Joiner | `detail <join> master`; Master Outer keeps all **detail** rows (`left join`) |
| Aggregator | `group by` |
| Sorter | pass-through CTE; its keys become the `order by` of window functions downstream |
| Router | one CTE per connected group; NULL-safe default group |
| Union | `union all`, columns mapped through `FIELDDEPENDENCY` |
| Target | `final` CTE casting each column to the target datatype |

Three principles, in [`CLAUDE.md`](CLAUDE.md) and [`docs/SPEC.md`](docs/SPEC.md):

1. **No hardcoding.** Nothing in `src/` mentions a name from the sample; a test enforces it, and
   all unit tests use unrelated synthetic mappings.
2. **Translate literally.** The converter reproduces what the mapping does, not what it probably
   meant. Suspected bugs become warnings.
3. **Never guess silently.** Anything approximate is an issue in the report
   (`error` / `warning` / `info`); `--strict` fails on errors.

## What I assumed, and what is not handled

Assumptions

- One model per target, `materialized='table'` (every sample target is truncated before load).
- Target dialect is DuckDB, so the output can be run and checked locally. Oracle-specific
  behaviour of the original (empty string = NULL, `DATE` arithmetic) is not emulated.
- Oracle `NUMBER` without declared precision → `double`; `NUMBER(p,s)` → `decimal(p,s)`.
- Model order comes from `ref()`; the workflow and sessions are ignored.

Not handled (reported as errors, never guessed)

- Lookup, Sequence Generator, Normalizer, Rank, Update Strategy, Stored Procedure, Java, SQL
  transformations; mapplets and reusable transformations; Source Qualifier SQL override,
  user-defined join, or several sources in one qualifier.
- Session-level overrides, pre/post SQL, incremental logic, row-error handling.
- Stateful variable ports other than the two recognised shapes (previous-row value; counter
  `IIF(cond, V + n, start)` with literal `n` and `start`).
- Functions outside the implemented set (unknown ones are emitted verbatim with an error).
- Shared upstream logic is not factored out: a mapping with several targets repeats the common
  CTEs in each model instead of `ref()`-ing an intermediate model.

## Where the converter is most likely to produce wrong output

Ordered by how much I would distrust it on a real migration.

1. **Decimal precision of intermediate ports.** PowerCenter may round a value to the declared
   scale of each port (it depends on the session's high-precision setting); the converter rounds
   only at the target cast. Six ports in the sample narrow a decimal on the way
   (`PORT_SCALE_NARROWING` warnings), e.g. an aggregate declared `decimal(10,0)` carrying 0.63.
   I could not verify the real behaviour without a PowerCenter instance.
2. **State between rows.** Stateful ports become window functions ordered by the upstream Sorter
   keys. If those keys are not unique, row order among ties is arbitrary in both systems, so
   results can differ. The first row of a `lag` is NULL where PowerCenter uses the datatype default.
3. **NULL and error semantics.** Division by zero rejects the row in PowerCenter and yields
   `inf` in DuckDB; `||` treats NULL as empty in PowerCenter; input-port default values
   (including `ERROR(...)`, which rejects the row) are not applied. All reported, none emulated.
4. **Dates.** `TO_DATE(TO_CHAR(x, 'DD-MM-YY'), 'DD-MM-YY')` relies on two-digit-year century
   rules that differ between engines; `DATE_DIFF` returns fractions in PowerCenter and whole
   boundaries in DuckDB (equal here only because both arguments are truncated).
5. **Aggregator corner cases.** A non-aggregate, non-group-by output returns the last row of the
   group in PowerCenter (`any_value` here, with a warning). An Aggregator without group-by on an
   empty input returns one row in SQL; I have not verified what PowerCenter does.
6. **Case-insensitive Sorter/Joiner options** and `Null Treated Low` on descending keys are not
   emulated (reported as info).
7. **Outer-join direction is correct but surprising.** The converter follows master/detail
   exactly; see the next section for what that does in the sample.

## What the conversion revealed about the sample mapping

Checking the output against the reference project showed that every difference traces back to
the mapping, not to the conversion. The converter reproduces these literally and flags them:

| Finding | Effect on real data | How it is flagged |
|---|---|---|
| `STG_ORDERS`, `STG_PRODUCTS`: dollar values wired to `*_CENTS` columns and cents to the plain ones | `orders.subtotal` is 0.17 for a 17.00 order (divided by 100 twice); every order lands in the `HIGH` value band | `CROSSED_CONNECTORS` |
| `CUSTOMER_360`: three-way rotation spend → pretax → tax → spend | three lifetime columns hold each other's values | `CROSSED_CONNECTORS` |
| `PRODUCT_DAILY_PERFORMANCE`: `MARGIN_PCT` and `PERISHABLE_SALES_FLAG` swapped | — | `CROSSED_CONNECTORS` |
| `EXP_CUSTOMER_ORDER_NUM`: "previous customer" variable assigned *above* the counter that reads it | `customer_order_number` is a global running number (1 … 61,465), not per customer | `VAR_ASSIGNED_BEFORE_READ` |
| `EXP_MARK_FIRST_CUSTOMER`: same ordering | `unique_customers` is always 0 | `VAR_ASSIGNED_BEFORE_READ` |
| Every Master Outer Join has the aggregate/lookup as detail | 483 orders without items disappear from `orders`; customers without orders disappear from `customers` | `OUTER_JOIN_DIRECTION` (info) |
| `IS_PERISHABLE` compares with `'Y'` / `'1'` | always 0 on the public seed data, which holds `True` / `False` — a mapping-vs-data mismatch that may be correct for the original Oracle data | visible only in the reference comparison |

I chose not to "fix" these. A migration tool that silently changes results is worse than one that
preserves a bug and points at it; the fix is a decision for whoever owns the pipeline.

## Verification

- **585 tests** (`uv run pytest`, about 5 s), plus 59 end-to-end checks. Most generate SQL from a small synthetic mapping and
  *execute* it in DuckDB on inline tables, then compare rows — joins with unmatched and NULL keys
  on both sides, router default groups, counters in every variable order, reserved-word column
  names. Text assertions are used only where the shape of the SQL is the requirement.
- **End-to-end** (`uv run pytest -m e2e`): converts the sample, runs `dbt build` on the public
  jaffle-shop seed data (61,948 orders, 90,900 items), and compares every shared column of the
  staging and core-mart models with the reference models, row by row. The columns touched by the
  defects above are an explicit allow-list, and the test also asserts that they *do* differ, so
  the list cannot go stale or hide a regression.
- The brief links `jaffle_shop_duckdb` (customers / orders / payments). The sample actually
  mirrors the newer `dbt-labs/jaffle-shop` (orders, items, products, supplies, stores), so that
  is the reference used. The five enriched marts have no reference; they are covered by
  invariants and by the reviewer's hand-derived checks.

Result of the comparison: all columns of `stg_customers`, `stg_locations`, `stg_order_items`,
`order_items` (except price), `customers` (except the money columns) match the reference on every
row; all remaining differences are the ones in the table above.

## Where a coding agent got something wrong, and how it was caught

The full log is in [`docs/agent-notes.md`](docs/agent-notes.md). The ones that mattered:

| What went wrong | Who | Caught by |
|---|---|---|
| Spec claimed DuckDB returns NULL on division by zero (it returns `inf`) | orchestrator (spec) | a test written from the spec failed against real DuckDB; the implementer hit it independently when executing a model |
| Spec described variable evaluation as plain top-to-bottom; that would have marked 140+ ordinary output ports as stateful | orchestrator (spec) | implementer, who knew outputs are evaluated after variables and reported the conflict instead of following the spec |
| Oracle `NUMBER` mapped to `decimal(15,0)`, silently rounding 12.50 to 13 | orchestrator (spec) | implementer, by executing the generated model on hand-made rows |
| Counter formula wrong whenever start ≠ step | orchestrator (spec) | implementer and test-writer, independently |
| A test asserted that a three-way connector rotation raises *no* warning — it encoded the implementation's limit as expected behaviour, and the sample contains exactly such a rotation | test-writer | independent reviewer |
| Intermediate port scale and port default values dropped without any issue | implementer (and a silent spec) | independent reviewer, re-deriving columns from the XML with its own scripts |
| Reserved-word list incomplete (`select left from t` does not parse) | implementer | reviewer, by mutation |
| No value-level test of the sample: a wrong join direction would have passed pytest | test-writer | reviewer |
| My own earlier claim that `EXP_MARK_FIRST_CUSTOMER` is stateful | orchestrator | implementer (it is simply always 0) |

Two patterns: most early errors were in the *spec*, and they surfaced because tests were written
from the spec by a different agent than the one writing the code, and because both were told to
execute SQL rather than read it. And the reviewer was only useful because it did not start from
the generated SQL — it rebuilt the expected result from the XML first.

## Process

1. **Read before building.** Opened every link in the brief; inspected the XML with throwaway
   scripts (transformation types, functions used, port orders, connectors) before any design.
   This is where the first mapping defect turned up.
2. **Plan, then one spec.** A short plan, then [`docs/SPEC.md`](docs/SPEC.md): scope, public
   API, one rule per transformation, known pitfalls. It doubles as PRD and technical design.
3. **Roles with separate ownership** ([`.claude/agents/`](.claude/agents)):
   `converter-dev` writes `src/`, `test-writer` writes `tests/` from the spec without reading
   the implementation, `reviewer` is read-only. A `PreToolUse` hook restricts each writer to its
   directory; a `PostToolUse` hook runs ruff on every edited file.
4. **Staged build.** Foundation → remaining transformations and stateful logic → review round.
   In each stage implementer and test-writer ran in parallel; disagreements were resolved in the
   spec, not by bending tests or code.
5. **Independent review**, then a fix round, then end-to-end comparison with the reference.
6. **A running log of mistakes** ([`docs/agent-notes.md`](docs/agent-notes.md)), kept from the first stage.

Honest caveats about the setup: the custom agent types were not picked up by the session that
built this (it had started in a different folder), so the agents ran as general-purpose agents
instructed to follow their role files, and directory ownership was by instruction rather than
enforced by the hook during this run. The plan also called for pytest in the hook; I reduced it
to ruff because tests are written before code and would have blocked every edit.

The direction I gave and the full text of every sub-agent brief are in
[`docs/PROMPTS.md`](docs/PROMPTS.md).

## What I would do next

- Verify the precision, default-value and empty-aggregate questions on a real PowerCenter run.
- Factor shared upstream CTEs into intermediate models instead of repeating them.
- An opt-in `--fix` mode for the lints (e.g. uncross connectors) producing a diff for review.
- Lookup and Sequence Generator, then a second dialect to prove the dialect layer.
