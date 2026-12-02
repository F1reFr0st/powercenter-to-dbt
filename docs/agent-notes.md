# Agent notes

Running log kept by the orchestrator: what each agent got wrong, how it was caught, and decisions
made along the way. Source material for the README.

## Stage 0 — scaffold (orchestrator)

- Inspected the sample XML by script before writing the spec. Found that in `EXP_CUSTOMER_ORDER_NUM`
  and `EXP_MARK_FIRST_CUSTOMER` the "previous value" variables are assigned *above* the port that
  reads them, so they hold the current row. Decision: translate literally and raise a warning.
- The plan said the hook would run ruff and pytest after every edit. Changed to ruff only:
  tests are written before the code, so pytest in a hook would fail on every edit and block agents.
  Agents run pytest explicitly instead.
- Custom agent types from `.claude/agents/` were not available in the running session (it had
  started in another folder), so agents ran as general-purpose agents told to follow their role
  file. Path restriction was by instruction in this session, not enforced by the hook.

## Stage 1 — foundation (converter-dev + test-writer in parallel)

Result: 361 tests, 360 pass. The one failure was a real spec error, caught independently by both agents.

Spec errors (written by the orchestrator, caught by agents):
- §3.4 claimed DuckDB returns NULL on division by zero. It returns `inf`. The test written from
  the spec failed against real DuckDB; converter-dev hit the same thing when executing a model.
  Fix: spec corrected; division is reported (`DIVISION_BY_ZERO`), not emulated.
- §3.5 described evaluation order as plain top-to-bottom. That would have flagged 140+ ordinary
  output ports as stateful, because in the export output ports sit above variable ports.
  converter-dev implemented the real PowerCenter order (inputs, variables, outputs) and reported
  the mismatch instead of following the spec. Spec corrected.
- §3.2 mapped Oracle `number` 15/0 to `decimal(15, 0)`. Executing `stg_orders` in DuckDB showed
  12.50 becoming 13. `number` without declared precision is now `double`.

Found in the sample by converter-dev (verified by the orchestrator against the connectors):
- `STG_ORDERS` / `STG_PRODUCTS`: dollar and cent values are wired to each other's target columns.
  Added a generic `CROSSED_CONNECTORS` lint rather than a fix.

Orchestrator correction of its own earlier claim: `EXP_MARK_FIRST_CUSTOMER` is not stateful at
all (every variable is assigned above its use), it is simply always 0.

## Stage 2+3 — joiner, aggregator, router, union, stateful variables, lints

Result: 509 tests pass; sample converts with 0 errors, 14 warnings; `dbt build` 16/16 on DuckDB.

Spec errors caught by agents:
- §3.5 counter formula (`start + n * (row_number - 1)`) is only right when start equals step:
  before the first reset PowerCenter counts from the datatype default 0. Caught independently by
  converter-dev (who special-cased it) and test-writer (who flagged it from PowerCenter semantics).
- test-writer flagged two things the spec asserts without evidence: an Aggregator with no
  group-by on empty input (SQL gives one row; unverified for PowerCenter) and `Null Treated Low`
  on a descending key. Both go to the README as unverified.

Found in the sample by converter-dev while executing models on hand-made data:
- `CUSTOMER_360`: a three-way rotation of connectors (spend → pretax → tax → spend) that the
  pair-based lint cannot see. Lint to be generalised from pairs to cycles.
- `PRODUCT_DAILY_PERFORMANCE`: `MARGIN_PCT` and `PERISHABLE_SALES_FLAG` swapped.

End-to-end comparison with dbt-labs/jaffle-shop (scripts/compare_reference.py): every staging
and core-mart column matches the reference on all rows except those affected by defects in the
mapping itself (crossed cents/dollars, global order counter, dropped orders without items,
perishable flag compared with 'Y'/'1' while data has True/False).

## Review round — independent reviewer (read-only)

The reviewer re-derived each target column from the XML with its own scripts (not the project's
parser), executed eight models on edge-case tables, and checked `orders` against an independent
Python simulation of PowerCenter semantics. Verdict: no generated SQL contradicts the XML; all 15
joiners have the right direction. What it did find:

Converter-dev omissions (silent, now reported as issues):
- Intermediate port precision/scale ignored: a `decimal(10,0)` aggregate port carries 0.63
  unrounded. Not emulated (depends on PowerCenter's high-precision setting, unverified), now
  raised as `PORT_SCALE_NARROWING`.
- Port `DEFAULTVALUE` parsed but never used → `PORT_DEFAULT_IGNORED`.
- Reserved-word quoting list incomplete (`select left from t` fails in DuckDB).
- Missing transformation definition produced a misleading error and a model that did not parse.
- `SUBSTR(s, 0, n)` and `CONCAT` NULL handling differ from PowerCenter.

Test-writer gaps:
- A test asserted that a three-way connector rotation raises *no* warning — it had encoded the
  implementation's limitation as expected behaviour. The sample contains exactly such a rotation.
- No value-level test of the sample: a wrong join direction would still have passed pytest.
  The reference comparison lived only in a script. Now `tests/test_e2e_duckdb.py`.
- The counter branch for start ≠ step before the first reset had no test.

Orchestrator gap: the spec never said what to do with port scale or port defaults, so both
agents were consistent with a silent spec. Spec extended.

Sample defect made visible by the reviewer: every Master Outer Join keeps the aggregate/lookup
side and drops pipeline rows (483 orders without items disappear). Translated literally; an
`OUTER_JOIN_DIRECTION` info now states the kept side for each outer joiner.
