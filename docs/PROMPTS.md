# Prompts

Tool: Claude Code (desktop app). One session acted as orchestrator: it wrote the spec, split the
work into stages, briefed the sub-agents and checked what came back. I set the direction and
approved the plan; the orchestrator wrote the briefs below.

## Direction I gave

1. **Initial prompt.** Read the assignment brief, follow every link in it (the sample XML, the
   reference dbt project) and draft a plan for the work.
2. **Process.** Plan first. Split the work between several agents, each with access only to its
   own part, rather than one agent doing everything; use hooks; write requirements down before
   code. I asked for a PRD and a TRD; the orchestrator argued that was too heavy for a task of
   this size and proposed one spec, three roles with separate ownership and hooks. I accepted.
3. **Engine.** I asked why DuckDB rather than Postgres and where the work would run. I chose
   DuckDB: it is the engine of the reference project and a reviewer has nothing to set up. The
   dialect sits in its own layer (`src/pc2dbt/dialect.py`).
4. **Scope.** The time estimate in the brief is a guideline, not a cap: cover all 16 targets and
   verify them properly rather than cut stages to fit the estimate.
5. **Plan approval.** Plan mode; the plan was revised twice before I approved it. After that the
   orchestrator ran the stages on its own and reported between them.

## Orchestrator briefs to sub-agents

Full text, in the order they were sent. Two edits only: the absolute path of my local checkout
is replaced by `<repo>`, and the commit hashes mentioned refer to per-stage commits that were
squashed into one before publishing. Role definitions are in [`.claude/agents/`](../.claude/agents).

Three things recur in every implementation brief, because they are where agents usually go
wrong: verify by executing SQL rather than by reading it; report a conflict with the spec instead
of working around it; do not edit the other agent's directory.

### 1. Docs lookup — How to scope hooks and permissions per sub-agent

Asked before writing the agent definitions, so that directory ownership would be enforced by a hook and not only by instruction.

~~~text
I'm setting up a Claude Code project with three custom subagents in `.claude/agents/` (converter-dev, test-writer, reviewer) and want to restrict which directories each one may write to (converter-dev: only `src/`, test-writer: only `tests/`, reviewer: read-only). Please check the current official Claude Code docs (hooks reference, subagents page, settings) and answer precisely, with doc URLs:

1. Subagent frontmatter: what fields are supported today (name, description, tools, disallowedTools, model, permissionMode, hooks, skills, ...)? Specifically: can a subagent `.md` file declare its own `hooks:` in frontmatter (e.g. a PreToolUse hook that only fires for that subagent)? Show the exact YAML syntax if yes.
2. Hook input JSON for PreToolUse / PostToolUse: does it include any field identifying which subagent made the tool call (e.g. `agent_type`, `agent_id`, `subagent_type`)? Exact field names.
3. How does a PreToolUse command hook block a tool call (exit code 2 + stderr, or JSON `permissionDecision: "deny"`)? Give the minimal correct form for both.
4. Exact shape of `.claude/settings.json` for a PostToolUse hook matching `Edit|Write` that runs a shell command, and whether `$CLAUDE_PROJECT_DIR` is available in the command.
5. Are project agents in `.claude/agents/` picked up by an already-running session if the files are created mid-session, or only at session start? Is there any reload mechanism?
6. Can permission rules in settings (`permissions.deny` like `Edit(tests/**)`) be scoped per-subagent, or are they global only?

Keep the answer compact: one short section per question, exact syntax snippets, and say explicitly where the docs are silent or you are unsure.
~~~

### 2. converter-dev — Stage 1: foundation

Ran in parallel with brief 3.

~~~text
You are acting as the `converter-dev` agent of this project. Project: <repo> (Python 3.12, uv; `.venv` is already synced). First read `.claude/agents/converter-dev.md` (your role definition — follow it exactly; you may create/edit files ONLY under `src/`), then `CLAUDE.md` and `docs/SPEC.md` fully — the spec is the contract, and another agent is writing tests from it in parallel against the public API in §2.1, so keep names and signatures exactly as specified.

Stage 1 scope — build the foundation, end to end, for the simple transformation types:

1. `src/pc2dbt/model.py` — dataclasses per §2.2.
2. `src/pc2dbt/parser.py` — `parse_file`, `parse_string` (§2.1). The sample is `input/FLOWLINE_DEMO_JAFFLESHOP.xml` (encoding Windows-1252, has a DOCTYPE; note XML attribute spacing like `NAME ="X"`). Parse ALL transformation types into the model now (groups, REF_FIELD, FIELDDEPENDENCY, sort keys, TABLEATTRIBUTEs, ASSOCIATED_SOURCE_INSTANCE, MAPPINGVARIABLE), even those converted in later stages.
3. `src/pc2dbt/report.py` — `Issue`.
4. `src/pc2dbt/dialect.py` and `src/pc2dbt/expr.py` — the complete expression language of §3.4 (tokenizer, parser, AST, renderer, function table, date-format translation, `$$` params, datatype mapping of §3.2).
5. `src/pc2dbt/graph.py` + `src/pc2dbt/transforms.py` + `src/pc2dbt/convert.py` — model shape of §3.1, Source Qualifier and target rules of §3.2, and from §3.3: Expression (variable ports that only reference inputs or variables defined above them — inline; if a variable needs a previous-row value, emit an `error` Issue and `null` for now, stage 3 will implement §3.5), Filter, Sorter, and the "anything else" fallback (so Joiner/Aggregator/Router/Union currently produce the UNSUPPORTED CTE + error Issue rather than a crash). Design `transforms.py` so the remaining types can be added as one builder each without restructuring: note that a Router yields one CTE per output group and Joiner/Union have several upstreams, so a graph "node" should be (instance, group) and a builder should receive its upstream nodes keyed by input group/side.
6. `src/pc2dbt/emit.py` and `src/pc2dbt/cli.py` — §4 and the CLI in §2.1.

Verify by running: `uv run ruff check . && uv run ruff format src`, then `uv run pc2dbt convert input/FLOWLINE_DEMO_JAFFLESHOP.xml --out dbt_project` must produce 16 model files without crashing; read a few generated models (the simplest staging ones that use only Source Qualifier/Expression/Sorter should be fully correct already) and execute at least two of them in DuckDB (python `duckdb` package is installed) against tiny hand-made source tables, substituting the `{{ source(...) }}` jinja by hand, to confirm they run and give the values you expect. `uv run pytest` may show failures in tests the other agent is still writing — do not edit `tests/`; if a test contradicts the spec, report the exact case.

Do not commit. Report: files written, what you verified and the results, the list of issue codes you introduced, any place where the spec was ambiguous or wrong, and anything surprising in the XML.
~~~

### 3. test-writer — Stage 1: tests from the spec

Ran in parallel with brief 2.

~~~text
You are acting as the `test-writer` agent of this project. Project: <repo> (Python 3.12, uv; `.venv` is already synced, `pytest` and `duckdb` installed). First read `.claude/agents/test-writer.md` (your role definition — follow it exactly; you may create/edit files ONLY under `tests/`), then `CLAUDE.md` and `docs/SPEC.md` fully. Another agent is implementing `src/` in parallel from the same spec; you write the tests independently, against the public API in §2.1. Do not read `src/` to decide expectations.

Stage 1 scope:

1. `tests/helpers.py` — small builders that produce valid PowerCenter export XML strings for a synthetic mapping (sources, targets, transformations with ports/attributes/groups, instances, connectors, mapping variables), plus a helper that takes generated model SQL, substitutes `{{ config(...) }}`, `{{ source('a','b') }}`, `{{ ref('x') }}` and `{{ var("n", "default") }}` so the SQL can run in an in-memory DuckDB, and returns rows. Copy the real XML structure and attribute names from `input/FLOWLINE_DEMO_JAFFLESHOP.xml` (look at it with grep/small reads; it is 4,700 lines). Use names unrelated to the sample (e.g. `SRC_WIDGETS`, `QTY`).
2. `tests/test_expr.py` — table-driven tests for the whole expression language in §3.4: precedence, literals and `''` escapes, comments, case-insensitivity, every function row of the table, nested IIF flattening, 2-argument IIF warning, date-format token translation and the unknown-token error, `$$PARAM`, `COUNT(*)`, unknown function → verbatim + error Issue, syntax errors → `ExprError`, missing env name → `ExprError`, `referenced_names`. Where possible check behaviour by executing the rendered SQL in DuckDB (e.g. `select <rendered>` with env mapping names to literals) rather than comparing strings.
3. `tests/test_parser.py` — `parse_string` on synthetic XML: sources/targets/columns, port order preserved, port helpers (`is_input`, `is_output`, `is_variable`, `is_master`), Union type normalisation, router groups and `ref_field`, field dependencies, sort keys, table attributes, instance vs transformation names, associated sources, mapping variables, tolerance to unknown tags. Plus one test that `parse_file` reads the real sample (3 mappings, 16 targets, 12 sources) — counts only.
4. `tests/test_transforms_basic.py` — via `convert()` on synthetic mappings, executed in DuckDB: Source Qualifier → target pass-through with renames; `source()` vs `ref()` selection rule; Select Distinct; Source Filter warning; Sql Query override error; target casts and unconnected target column → null + warning; Expression with pass-through, output and variable ports (variables defined above their use, chained); unconnected input port → null + warning; Filter including NULL condition; Sorter as pass-through (and Distinct); unknown transformation type → UNSUPPORTED CTE + error Issue without crashing; model/CTE naming and lower-casing; instance name differing from transformation name; deterministic output (convert twice → identical SQL).
5. `tests/test_no_hardcoding.py` — scan `src/` for identifiers that come from the sample XML (derive the list from the XML at test time: source/target table names, mapping names, transformation instance names and distinctive column names; exclude generic words that are also PowerCenter keywords or too common, and document the exclusion list).

Do not write tests for Joiner, Aggregator, Router, Union or stateful variables yet (later stages). Run `uv run pytest` and `uv run ruff check tests && uv run ruff format tests`. Failures because `src/` is incomplete are expected; just report them. Do not commit.

Report: files written, test counts (pass/fail) with the reason for each failing group, and every spec ambiguity you hit (mark those tests with `# SPEC?`).
~~~

### 4. converter-dev — Stage 2+3: remaining transformations, stateful variables, lints

Ran in parallel with brief 5. Sent after the spec was corrected for the errors both agents reported in stage 1.

~~~text
Stage 2+3 for converter-dev: implement the remaining transformation types, stateful variables and two lints. Stage 1 is committed (d48913a). Your three spec findings were right and `docs/SPEC.md` is updated — re-read §2.1 ("Details fixed after stage 1", incl. the fixed issue-code names), §3.2 (`number` → `double`), §3.3, §3.4 (division text) and §3.5 (corrected evaluation order, two lints) before coding. Same role rules: edit only `src/`, do not commit.

Scope:
1. §3.2 datatype fix: `number` → `double`.
2. §3.3 builders: Joiner (all four join types; master/detail by port type; condition parsed with the expression parser and resolved to the correct side), Aggregator (group-by ports, global aggregate when none, variable ports inlined, non-aggregate output → `any_value` + `AGG_NON_AGGREGATE_PORT`), Router (one CTE per connected output group, `REF_FIELD` mapping, default group with NULL-safe negation, groups in `ORDER`), Union (input groups in `ORDER`, `FIELDDEPENDENCY` then positional fallback).
3. §3.5: previous-row value via `lag` and the counter-with-reset pattern (two CTEs), ordering context from the nearest upstream Sorter traced through pass-through ports of row-preserving transformations, `Null Treated Low` → nulls first/last, `STATEFUL_NO_ORDERING` when it cannot be traced, `STATEFUL_VARIABLE` for unsupported shapes, `LAG_FIRST_ROW` info.
4. Lints: `VAR_ASSIGNED_BEFORE_READ` (define the trigger generically and state the exact rule you implemented in your report) and `CROSSED_CONNECTORS`.
5. Rename/align any stage-1 issue codes that differ from the fixed list in §2.1.

Verify: `uv run ruff check src && uv run ruff format src`; `uv run pytest` (a test-writer is adding stage-2/3 tests in parallel — failures there may be yours or theirs; report contradictions with the spec, do not edit tests); convert the sample and confirm zero `error`-level issues remain, or list exactly which and why. Then prove behaviour by execution, not by reading: load small hand-made `raw_*` tables into DuckDB, build all 16 models in dependency order (substitute the jinja), and check by hand-computed expectations at least: one model per join type present in the sample incl. unmatched rows, the router+union path (rows with region values hitting each group and none), one aggregator, and the counter model (show the literal global-counter behaviour on 2 customers × 2 orders and a NULL customer). Report the actual query outputs you compared.

Report: files changed, verification results, remaining issues by code and count for the sample, the exact lint rules, and anything in the spec that was ambiguous or wrong.
~~~

### 5. test-writer — Stage 2+3: tests

Ran in parallel with brief 4.

~~~text
Stage 2+3 for test-writer: tests for Joiner, Aggregator, Router, Union, stateful variable ports and the two lints. Stage 1 is committed (d48913a). `docs/SPEC.md` is updated after your findings — re-read §2.1 ("Details fixed after stage 1": helper properties, `$$` prefix kept, DECODE default, errors never raise, and a fixed list of issue codes you can now assert on by name), §3.2 (`number` → `double`), §3.3, §3.4 (division: DuckDB gives `inf`, reported as `DIVISION_BY_ZERO` info, not emulated) and §3.5 (corrected evaluation order: inputs, then variables top to bottom, then outputs; two lints). Same role rules: edit only `tests/`, expectations from the spec not from `src/`, do not commit.

Scope:
1. Fix `test_division_by_zero_gives_null_as_the_spec_states` to the corrected spec, switch fragile issue lookups to the fixed code names, and add a test for `number` 15/0 → `double` (a fractional value must survive source → target).
2. `tests/test_transforms_joiner.py`: all four join types executed in DuckDB with unmatched rows on both sides and a NULL key; master/detail side taken from port type (make master and detail ports share base names with suffixes, as PowerCenter does); condition written in either order (`A = B1` and `B1 = A`); unknown join type → `JOIN_TYPE_UNKNOWN`.
3. `tests/test_transforms_aggregator.py`: group-by on one and several ports, SUM/COUNT/MIN/MAX/AVG, `COUNT(*)`, aggregate over an expression (`SUM(IIF(...))`), NULL inputs, no group-by → one row (also on empty input), non-aggregate output port → `AGG_NON_AGGREGATE_PORT`, aggregate used outside an Aggregator → `AGGREGATE_OUTSIDE_AGGREGATOR`.
4. `tests/test_transforms_router_union.py`: router with two conditional groups + default, each feeding a different target or a union; a row matching two groups goes to both; NULL condition goes to default only; unconnected groups produce no CTE; group ports resolved through `REF_FIELD`; union of 2 and 3 inputs keeps duplicates, maps via `FIELDDEPENDENCY` even when input port order differs from output order.
5. `tests/test_stateful.py` (§3.5), all executed in DuckDB with a Sorter upstream: variable above its use is current-row (inline); previous-row via later variable → lag, first row NULL + `LAG_FIRST_ROW`; counter with reset where the "previous" variable is defined BELOW the counter (true per-group numbering: expect 1,2,1,2,3 …) and where it is defined ABOVE (literal behaviour: counter never resets except on NULL key → expect a global running number, plus `VAR_ASSIGNED_BEFORE_READ` warning); an output port placed above the variables it reads still sees current-row values; ordering traced through an intermediate Expression/Filter; `Null Treated Low`; no Sorter upstream → `STATEFUL_NO_ORDERING` and SQL still parses; unsupported stateful shape → `STATEFUL_VARIABLE`, port is null, no crash.
6. `CROSSED_CONNECTORS` lint: fires for a swapped pair into a target and into a transformation, not for ordinary renames.
7. `tests/test_sample.py`: converts the real XML — 16 models with expected names derived from the XML targets (not a hard-coded list), no `error`-level issues, both lints present, byte-identical output on a second run, every model's SQL parses in DuckDB when run in dependency order against empty tables created from the XML source definitions.

Run `uv run pytest`, `uv run ruff check tests && uv run ruff format tests`. The implementer is working in parallel; failures from missing code are expected. Report: files, pass/fail counts with reasons, every ambiguity (`# SPEC?`), and any case where you believe the implementation is wrong rather than the test.
~~~

### 6. reviewer — Independent semantic review

Read-only. The point of the brief is the order of work: derive from the XML first, compare second.

~~~text
You are acting as the `reviewer` agent of this project. Project: <repo>. First read `.claude/agents/reviewer.md` (your role definition — follow it exactly: you are READ-ONLY, no file edits anywhere in the project, no commits; scratch files only under /tmp), then `CLAUDE.md` and `docs/SPEC.md`.

Context: a converter from Informatica PowerCenter mapping XML to dbt models (DuckDB dialect). Input: `input/FLOWLINE_DEMO_JAFFLESHOP.xml` (3 mappings, 16 targets). Code: `src/pc2dbt/`. Generated output: `dbt_project/` (regenerate with `uv run pc2dbt convert input/FLOWLINE_DEMO_JAFFLESHOP.xml --out /tmp/pc2dbt_review_out` if you want a fresh copy). A DuckDB file with the 16 models built on real seed data plus raw tables in schema `raw` is at `dbt_project/pc2dbt_output.duckdb` (open it read-only: `duckdb.connect(path, read_only=True)` via `.venv/bin/python`). Tests: `uv run pytest`.

Your job is an independent semantic review. Do NOT start from the generated SQL and check it "looks right". For each model below, first derive from the XML alone (write a small script with xml.etree under /tmp if useful — do not reuse pc2dbt's parser for this derivation) what each target column must be: follow CONNECTORs backwards from the target instance, read each transformation's ports, PORTTYPE, EXPRESSION, GROUPs, TABLEATTRIBUTEs. Only then compare with the generated model.

Models to cover in full: `stg_locations` (router + union), `stg_supplies` (joiner), `orders` and `order_items` (core marts: joiners, aggregators, variable ports), `order_financials`, `store_daily_kpis` and `customer_360` (enriched: router/union, stateful variables, mapping parameter, filter). Spot-check the rest.

Points that deserve the hardest look:
- Joiner direction. For every Joiner in the three mappings decide from PORTTYPE which upstream is master and which is detail, then what `Join Type` therefore keeps (PowerCenter: Normal = inner; Master Outer keeps all DETAIL rows; Detail Outer keeps all MASTER rows). Check the generated `left/right/inner join` and which side each selected column and each side of the join condition comes from. List every joiner with: master instance, detail instance, join type, rows preserved, verdict.
- Variable ports: PowerCenter evaluates input ports, then variable ports top to bottom, then output ports. Check `EXP_CUSTOMER_ORDER_NUM` and `EXP_MARK_FIRST_CUSTOMER` literally and say what value each row gets; check the generated window SQL reproduces exactly that (including which Sorter supplies the ordering and whether its keys were traced correctly).
- Router default groups and NULL conditions; Union column mapping by FIELDDEPENDENCY.
- Aggregators: group-by ports, and any output that is neither group-by nor aggregate.
- Target column wiring: confirm column-by-column that each `final` CTE takes the port the CONNECTOR says, especially where names differ.
- Datatype casts in `final` vs the TARGETFIELD definitions; anything that could silently round or truncate.
- Expression translation: IIF/ISNULL/TRUNC/DATE_DIFF argument order/TO_DATE-TO_CHAR formats/`$$RUN_DATE`.
- Anything translated approximately that is NOT listed in `dbt_project/conversion_report.md`.
- `src/`: any dependence on sample names or sample-specific shapes; code paths that would silently produce wrong SQL for inputs slightly different from the sample (e.g. a Joiner whose condition has several ANDed comparisons, a port name that is an SQL reserved word, two instances of the same transformation, an Expression after a Router, a name that differs only by case).
- Tests: tests that would still pass if the implementation were wrong in the way they claim to check.

Where it helps, verify by execution on small tables you create in an in-memory DuckDB rather than by reading.

Report findings most severe first, each with: model/column or file:line, what is wrong, the concrete input that shows it, the correct result. Then the full joiner table. Then what you verified as correct, and what you did not check. Distinguish clearly between (a) converter bugs, (b) defects in the sample mapping that the converter reproduces faithfully, and (c) spec problems.
~~~

### 7. converter-dev — Review round: fixes

Ran in parallel with brief 8.

~~~text
Review round for converter-dev: the independent reviewer found no SQL that contradicts the XML, but several things the converter drops silently. Stage 2+3 is committed (d624e87). `docs/SPEC.md` is updated: re-read the new block "Added after the stage-3 review" at the end of the §2.1 details, and in §3.5 the generalised crossed-connectors lint (cycles of any length) and "Counter before the first reset". Same role rules: edit only `src/`, do not commit.

Implement:
1. `CROSSED_CONNECTORS` for cycles of any length ≥ 2 (the sample's CUSTOMER_360 has a 3-way rotation that currently gets no warning). One warning per cycle, members listed in order, deterministic.
2. `PORT_SCALE_NARROWING`, `PORT_DEFAULT_IGNORED`, `OUTER_JOIN_DIRECTION`, `JOINER_CASE_INSENSITIVE`, `ORDERING_TIES`, `SUBSTR_START_ZERO` (+ literal 0 → 1), `CONCAT_NULL` for the CONCAT function, exactly as specified. Keep each rule a small, separately readable function.
3. `TRANSFORMATION_NOT_FOUND`: instance whose definition is missing → clear error message and a typed-null placeholder CTE exposing the columns consumers read, so the model still parses (today it says "type 'Expression' is not supported" and `final` selects columns that do not exist).
4. Reserved words: complete the quoting list per the spec (verified: `select left from t` is a parser error in DuckDB 2.0.1). If DuckDB's own keyword list is easy to embed as a frozen set, prefer a complete list over the minimum in the spec; say what you did.
5. The reviewer also noted the message for a counter with non-literal step/start — confirm it is `STATEFUL_VARIABLE` with a message that says why.

Verify: ruff, `uv run pytest` (test-writer is updating tests in parallel, incl. flipping `test_rotation_of_three_columns_is_not_a_crossed_pair`), regenerate `dbt_project` from the sample, confirm still 0 errors and list the new warning/info counts by code with one example message each. Execute in DuckDB: a model with a port named `left`, the missing-definition mutation, and SUBSTR with start 0.

Report: files changed, verification output, per-code counts on the sample, and anything in these rules you found wrong or too noisy to be useful (say so rather than implementing noise).
~~~

### 8. test-writer — Review round: tests

Ran in parallel with brief 7.

~~~text
Review round for test-writer: the independent reviewer found gaps in the tests and several silent omissions in the converter that are now specified. Stage 2+3 is committed (d624e87). `docs/SPEC.md` is updated: re-read the block "Added after the stage-3 review" at the end of the §2.1 details, and in §3.5 the generalised crossed-connectors lint (cycles of any length) and "Counter before the first reset". Same role rules: edit only `tests/`, expectations from the spec, do not commit.

Scope:
1. `test_lints.py`: `test_rotation_of_three_columns_is_not_a_crossed_pair` now locks in a gap — a rotation of three (and four) MUST raise one `CROSSED_CONNECTORS` warning per cycle; two independent pairs still give two; plain renames and one-sided renames none.
2. New issue codes, one focused test group each, by execution where behaviour is involved: `TRANSFORMATION_NOT_FOUND` (model still parses and runs, placeholder columns null), `PORT_SCALE_NARROWING` (connector narrowing, double → decimal, expression reading a wider-scale port; NOT raised for equal or widening scale), `PORT_DEFAULT_IGNORED` (input and input/output ports with a default; NOT for output ports' `ERROR('transformation error')`), `OUTER_JOIN_DIRECTION` (one per outer joiner, message names the kept and the dropped instance correctly for Master Outer vs Detail Outer; none for Normal), `JOINER_CASE_INSENSITIVE`, `ORDERING_TIES`, `SUBSTR_START_ZERO` (literal 0 behaves as 1 when executed; non-literal start raises the info), `CONCAT` function info.
3. Reserved words: a mapping whose ports/columns are named `LEFT`, `RIGHT`, `FULL`, `JOIN`, `IS`, `LIKE`, `ORDER`, `GROUP`, `SELECT`, `TABLE`, `USER` converts to SQL that executes in DuckDB and returns the right values.
4. `test_stateful.py`: counter with start ≠ step where the condition is TRUE on the first row (PowerCenter starts from 0, so `IIF(cond, V + 5, 100)` gives 5, 10, 15 … until the first reset, then 100, 105 …); non-literal step or start → `STATEFUL_VARIABLE`.
5. `tests/test_e2e_duckdb.py` (marker `e2e`, listed in SPEC §6 but missing). Reference material is fetched by `scripts/fetch_reference.sh` into `reference/` (git-ignored: `reference/seeds/raw_*.csv`, `reference/models/{staging,marts}/*.sql` from the public dbt-labs/jaffle-shop). Read `scripts/compare_reference.py` — it already loads seeds typed from the XML, runs `dbt build`, renders the reference models and compares; you may import from it (add `scripts` to `sys.path` in the test) rather than duplicating. The test must: skip cleanly when `reference/` is absent; work in a tmp dir (convert the sample into `tmp_path`, never touch the tracked `dbt_project/`); assert `dbt build` passes 16/16; assert value-level equality with the reference for every shared column of the staging and core-mart models EXCEPT an explicit, commented allow-list of columns that differ because of defects in the sample mapping (crossed cents/dollars columns and what they feed, `customer_order_number`, `is_perishable`, the 483 orders without items missing from `orders`); and assert that those allow-listed columns really DO differ, so that the allow-list cannot hide a regression or go stale. Also assert a few invariants for the enriched marts that have no reference (row counts vs their driving model, key uniqueness). `uv run pytest` (default) must not run the e2e test unless the marker is selected or make it fast enough to run always — your call, say which; it currently takes about 5 s for dbt build plus comparison.
6. Clean up the stale `# SPEC?` comments that §2.1 has settled.

Run `uv run pytest`, `uv run pytest -m e2e`, ruff check/format on tests. The implementer is working in parallel. Report: files, pass/fail counts with reasons, any case where you believe the implementation or the spec is wrong.
~~~

### 9. converter-dev — Follow-up: split a noisy rule into levels

Sent after the implementer reported that one of the new rules was too noisy to be useful.

~~~text
Small follow-up for converter-dev: your deviations are accepted and your noise suggestion is now in the spec. In `docs/SPEC.md` §2.1, `PORT_SCALE_NARROWING` now has levels: `warning` only when an intermediate port narrows a decimal of larger scale; `info` when the value comes from a `double`, and for target columns. Your other three deviations (skip source-definition links, result-carrying ports only, `NULL` default not reported) are written into the spec as the rule. Please implement the level split in `src/pc2dbt/lints.py`, regenerate `dbt_project`, run `uv run pytest` and ruff, and report the new warning/info totals for the sample and the list of distinct places that remain at `warning` level for `PORT_SCALE_NARROWING`. Do not commit.
~~~
