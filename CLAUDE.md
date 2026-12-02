# pc2dbt — rules for agents

Converter from Informatica PowerCenter mapping XML to dbt models. Read `docs/SPEC.md` before
touching anything; it defines scope, the public API and every conversion rule.

## Commands

```bash
uv sync                      # install dev dependencies into .venv
uv run pytest                # unit tests (fast, no network)
uv run pytest -m e2e         # dbt build on DuckDB (slow)
uv run ruff check . && uv run ruff format --check .
uv run pc2dbt convert input/FLOWLINE_DEMO_JAFFLESHOP.xml --out dbt_project
```

## Hard rules

- **No hardcoding.** Nothing in `src/` may mention a table, column, mapping or transformation
  name from the sample XML. The converter derives everything from its input.
- **Never guess silently.** If something cannot be translated faithfully, emit an `Issue`
  (`info` / `warning` / `error`) and keep the output parseable. A wrong model that looks right is
  the worst outcome.
- **Translate literally.** Reproduce what the mapping does, not what it probably meant. Suspected
  bugs in the mapping become warnings, not fixes.
- Runtime code uses the standard library only. Python 3.12, type hints, small functions.
- Deterministic output: no timestamps, no set iteration order in generated files.
- Do not edit `input/`. Do not edit `docs/SPEC.md` — propose changes to the orchestrator instead.

## Who owns what

| Agent | May edit | Must not edit |
|---|---|---|
| `converter-dev` | `src/` | `tests/`, `docs/SPEC.md` |
| `test-writer` | `tests/` | `src/`, `docs/SPEC.md` |
| `reviewer` | nothing (read-only) | everything |

Tests are written from the spec, not from the implementation. If a test and the code disagree,
the spec decides; if the spec is silent or wrong, report it instead of bending either side.

## Reporting back

End every task with: what you changed (files), what you verified and how (commands + result),
and anything you found that contradicts the spec or looks wrong in the sample XML.
Log agent mistakes and how they were caught in `docs/agent-notes.md` (orchestrator maintains it).
