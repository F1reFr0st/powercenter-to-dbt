#!/usr/bin/env python3
"""End-to-end check: build the generated dbt project on jaffle-shop seed data and compare it,
column by column, with the public dbt-labs/jaffle-shop reference models.

This is a verification harness, not part of the converter, so it is allowed to know the
jaffle-shop names. Run `scripts/fetch_reference.sh` first.

    uv run python scripts/compare_reference.py [--xml input/...xml] [--project dbt_project]

Steps
1. Load reference/seeds/*.csv into schema `raw`, typed from the XML source definitions.
2. `dbt build` the generated project against that database.
3. Render the reference models (their few macros are expanded by regex) into schema `reference`.
4. For every model that exists on both sides, join on the key and count differing values per
   shared column. Prints a markdown report; exit code is always 0 (differences are findings).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

import duckdb

from pc2dbt.parser import parse_file

ROOT = Path(__file__).resolve().parent.parent

REFERENCE_ORDER = [
    "staging/stg_customers",
    "staging/stg_locations",
    "staging/stg_order_items",
    "staging/stg_orders",
    "staging/stg_products",
    "staging/stg_supplies",
    "marts/order_items",
    "marts/orders",
    "marts/customers",
    "marts/products",
    "marts/supplies",
    "marts/locations",
]

# model -> key columns (names on the generated side)
KEYS = {
    "stg_customers": ["customer_id"],
    "stg_locations": ["location_id"],
    "stg_order_items": ["order_item_id"],
    "stg_orders": ["order_id"],
    "stg_products": ["product_id"],
    "stg_supplies": ["supply_id", "product_id"],
    "order_items": ["order_item_id"],
    "orders": ["order_id"],
    "customers": ["customer_id"],
    "products": ["product_id"],
    "supplies": ["supply_id", "product_id"],
}

# generated column -> reference column, where the names differ but the meaning is the same
ALIASES = {
    "ordered_at_day": "ordered_at",
    "is_perishable": "is_perishable_supply",
    "supply_cost_per_product": "supply_cost",
    "lifetime_orders": "count_lifetime_orders",
    "first_order_date": "first_ordered_at",
    "last_order_date": "last_ordered_at",
}

SEED_TYPES = {"varchar2": "varchar", "timestamp": "timestamp", "date": "timestamp"}


def seed_type(datatype: str) -> str:
    return SEED_TYPES.get(
        datatype.lower(), "double" if datatype.lower().startswith("number") else "varchar"
    )


def load_seeds(con: duckdb.DuckDBPyConnection, xml: Path) -> None:
    folder = parse_file(xml)
    con.execute("create schema if not exists raw")
    for csv in sorted((ROOT / "reference" / "seeds").glob("*.csv")):
        table = folder.sources[csv.stem.upper()]
        cols = ", ".join(
            f"cast({c.name.lower()} as {seed_type(c.datatype)}) as {c.name.lower()}"
            for c in table.columns
        )
        con.execute(
            f"create or replace table raw.{csv.stem} as "
            f"select {cols} from read_csv('{csv}', all_varchar = true, header = true)"
        )


def render_reference(sql: str) -> str:
    sql = re.sub(r"\{\{\s*source\('ecom',\s*'(\w+)'\)\s*\}\}", r"raw.\1", sql)
    sql = re.sub(r"\{\{\s*ref\('(\w+)'\)\s*\}\}", r"reference.\1", sql)
    sql = re.sub(r"\{\{\s*cents_to_dollars\('(\w+)'\)\s*\}\}", r"(\1 / 100)::numeric(16, 2)", sql)
    sql = re.sub(
        r"\{\{\s*dbt\.date_trunc\('day',\s*'(\w+)'\)\s*\}\}", r"date_trunc('day', \1)", sql
    )
    sql = re.sub(
        r"\{\{\s*dbt_utils\.generate_surrogate_key\(\[([^\]]*)\]\)\s*\}\}",
        lambda m: "md5(concat_ws('-', " + m.group(1).replace("'", "") + "))",
        sql,
    )
    if "{{" in sql:
        raise ValueError(f"unrendered jinja left in reference model:\n{sql}")
    return sql


def build_reference(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("create schema if not exists reference")
    for rel in REFERENCE_ORDER:
        path = ROOT / "reference" / "models" / f"{rel}.sql"
        name = path.stem
        con.execute(
            f"create or replace table reference.{name} as {render_reference(path.read_text())}"
        )


def columns(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> list[str]:
    rows = con.execute(
        "select column_name from information_schema.columns "
        "where table_schema = ? and table_name = ? order by ordinal_position",
        [schema, table],
    ).fetchall()
    return [r[0] for r in rows]


def compare(con: duckdb.DuckDBPyConnection, model: str) -> list[str]:
    gen_cols = columns(con, "main", model)
    ref_cols = columns(con, "reference", model)
    if not gen_cols or not ref_cols:
        return [f"### {model}\n\nmissing on {'generated' if not gen_cols else 'reference'} side\n"]
    keys = KEYS[model]
    on = " and ".join(f"g.{k} is not distinct from r.{ALIASES.get(k, k)}" for k in keys)
    n_gen = con.execute(f"select count(*) from main.{model}").fetchone()[0]
    n_ref = con.execute(f"select count(*) from reference.{model}").fetchone()[0]
    n_join = con.execute(
        f"select count(*) from main.{model} g join reference.{model} r on {on}"
    ).fetchone()[0]
    out = [
        f"### {model}",
        "",
        f"rows: generated {n_gen}, reference {n_ref}, matched on key {n_join}",
        "",
        "| column | reference column | differing rows | example (generated / reference) |",
        "|---|---|---|---|",
    ]
    shared = []
    for col in gen_cols:
        ref_col = ALIASES.get(col, col)
        if ref_col in ref_cols:
            shared.append((col, ref_col))
    for col, ref_col in shared:
        # compare as text after normalising numbers and booleans so 1/true and 7.00/7 agree
        g, r = f"g.{col}", f"r.{ref_col}"
        norm = (
            "case when lower(cast({x} as varchar)) = 'true' then '1.0' "
            "when lower(cast({x} as varchar)) = 'false' then '0.0' "
            "when try_cast({x} as double) is not null "
            "then cast(round(try_cast({x} as double), 4) as varchar) "
            "else cast({x} as varchar) end"
        )
        diff = f"{norm.format(x=g)} is distinct from {norm.format(x=r)}"
        example = f"cast({g} as varchar) || ' / ' || coalesce(cast({r} as varchar), 'NULL')"
        n_diff, ex = con.execute(
            f"select count(*), any_value({example}) "
            f"from main.{model} g join reference.{model} r on {on} where {diff}"
        ).fetchone()
        out.append(f"| {col} | {ref_col} | {n_diff} | {ex or ''} |")
    only_gen = [c for c in gen_cols if ALIASES.get(c, c) not in ref_cols]
    only_ref = [c for c in ref_cols if c not in {r for _, r in shared}]
    out += [
        "",
        f"only in generated: {', '.join(only_gen) or '-'}",
        "",
        f"only in reference: {', '.join(only_ref) or '-'}",
        "",
    ]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml", default=str(ROOT / "input" / "FLOWLINE_DEMO_JAFFLESHOP.xml"))
    ap.add_argument("--project", default=str(ROOT / "dbt_project"))
    ap.add_argument("--skip-dbt", action="store_true")
    args = ap.parse_args()
    project = Path(args.project)
    db = project / "pc2dbt_output.duckdb"

    if not args.skip_dbt:
        db.unlink(missing_ok=True)
        con = duckdb.connect(str(db))
        load_seeds(con, Path(args.xml))
        con.close()
        dbt = Path(sys.executable).parent / "dbt"
        run = subprocess.run(
            [str(dbt), "build", "--project-dir", str(project), "--profiles-dir", str(project)],
            cwd=project,
            capture_output=True,
            text=True,
        )
        tail = "\n".join(run.stdout.strip().splitlines()[-25:])
        print(f"## dbt build (exit code {run.returncode})\n\n```\n{tail}\n```\n")
        if run.returncode != 0:
            return 0

    con = duckdb.connect(str(db))
    build_reference(con)
    print("## Comparison with dbt-labs/jaffle-shop\n")
    for model in KEYS:
        print("\n".join(compare(con, model)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
