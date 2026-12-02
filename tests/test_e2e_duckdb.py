"""End to end (SPEC §6): convert the sample, `dbt build` it on the jaffle-shop seeds and compare
with the public dbt-labs/jaffle-shop reference models.

Run with ``uv run pytest -m e2e`` after ``scripts/fetch_reference.sh``; skipped when the
reference material is absent. Everything happens in a temporary directory — the tracked
``dbt_project/`` is never touched.

This file is a verification harness for one concrete sample, so unlike the unit tests it is
allowed to know the sample's names (as ``scripts/compare_reference.py`` is).

The generated project differs from the reference in a known set of columns, every one caused
by a defect in the sample mapping that the converter translates literally (SPEC §5). Those
columns are listed in KNOWN_DIFFERENCES with the reason. The test asserts both directions:
every other shared column is equal, and every listed column really differs — so the list can
neither hide a regression nor go stale.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from pc2dbt.convert import convert
from pc2dbt.emit import write_project
from pc2dbt.parser import parse_file

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "input" / "FLOWLINE_DEMO_JAFFLESHOP.xml"
REFERENCE = ROOT / "reference"

pytestmark = pytest.mark.e2e

CROSSED = (
    "staging mapping wires the dollar value (x / 100) into the *_CENTS column and the cents "
    "value into the plain column (CROSSED_CONNECTORS)"
)
FROM_CROSSED_ORDERS = "computed from stg_orders, whose cents/dollars columns are crossed"
FROM_CROSSED_PRODUCTS = "computed from stg_products.product_price, which holds cents"
COUNTER = (
    "the 'previous customer' variable is assigned above the counter, so the counter never "
    "resets per customer (VAR_ASSIGNED_BEFORE_READ)"
)
PERISHABLE = (
    "the mapping tests PERISHABLE = 'Y' OR PERISHABLE = '1' while the seed holds 'True' / "
    "'False', so the flag is 0 on every row and differs wherever the reference says true"
)

# model -> {generated column: why it legitimately differs from the reference}
KNOWN_DIFFERENCES: dict[str, dict[str, str]] = {
    "stg_customers": {},
    "stg_locations": {},
    "stg_order_items": {},
    "stg_orders": {
        "subtotal_cents": CROSSED,
        "tax_paid_cents": CROSSED,
        "order_total_cents": CROSSED,
        "subtotal": CROSSED,
        "tax_paid": CROSSED,
        "order_total": CROSSED,
    },
    "stg_products": {"product_price": CROSSED},
    "stg_supplies": {"is_perishable": PERISHABLE},
    "order_items": {"product_price": FROM_CROSSED_PRODUCTS},
    "orders": {
        "subtotal": FROM_CROSSED_ORDERS,
        "tax_paid": FROM_CROSSED_ORDERS,
        "order_total": FROM_CROSSED_ORDERS,
        "order_items_subtotal": FROM_CROSSED_PRODUCTS,
        "customer_order_number": COUNTER,
    },
    "customers": {
        "lifetime_spend": FROM_CROSSED_ORDERS,
        "lifetime_spend_pretax": FROM_CROSSED_ORDERS,
        "lifetime_tax_paid": FROM_CROSSED_ORDERS,
    },
    "products": {"product_price": FROM_CROSSED_PRODUCTS},
    "supplies": {"is_perishable": PERISHABLE},
}

# The only model whose row count differs: the mapping inner-joins orders to their items, so
# orders without any item are missing. The expected gap is computed from the seeds.
ROW_COUNT_EXCEPTIONS = {"orders"}

ROW_RE = re.compile(r"^rows: generated (\d+), reference (\d+), matched on key (\d+)$")
COLUMN_RE = re.compile(r"^\| (\w+) \| (\w+) \| (\d+) \|")


def load_comparison_module():
    scripts = str(ROOT / "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import compare_reference

    return compare_reference


class Built:
    """The generated project built by dbt, plus the reference models, in one DuckDB file."""

    def __init__(self, con: duckdb.DuckDBPyConnection, dbt: subprocess.CompletedProcess, cmp):
        self.con = con
        self.dbt = dbt
        self.cmp = cmp
        self._reports: dict[str, tuple[tuple[int, int, int], dict[str, int]]] = {}

    def scalar(self, sql: str):
        return self.con.execute(sql).fetchone()[0]

    def report(self, model: str) -> tuple[tuple[int, int, int], dict[str, int]]:
        """((generated rows, reference rows, matched on key), {shared column: differing rows})
        parsed from the markdown that scripts/compare_reference.py produces."""
        if model not in self._reports:
            counts, differing = None, {}
            for line in self.cmp.compare(self.con, model):
                if match := ROW_RE.match(line):
                    counts = tuple(int(g) for g in match.groups())
                elif match := COLUMN_RE.match(line):
                    differing[match.group(1)] = int(match.group(3))
            assert counts is not None, f"{model}: no row counts in the comparison report"
            assert differing, f"{model}: no shared columns in the comparison report"
            self._reports[model] = (counts, differing)
        return self._reports[model]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    seeds = REFERENCE / "seeds"
    if not (seeds.is_dir() and any(seeds.glob("*.csv")) and (REFERENCE / "models").is_dir()):
        pytest.skip("reference/ is absent: run scripts/fetch_reference.sh first")
    dbt = Path(sys.executable).parent / "dbt"
    if not dbt.exists():
        pytest.skip("dbt is not installed in this environment")
    cmp = load_comparison_module()

    project = tmp_path_factory.mktemp("e2e") / "project"
    write_project(convert(parse_file(SAMPLE)), project)
    profile = (project / "profiles.yml").read_text()
    db_name = re.search(r"path:\s*['\"]?([^\s'\"]+)", profile).group(1)
    db = project / db_name

    con = duckdb.connect(str(db))
    cmp.load_seeds(con, SAMPLE)
    con.close()
    run = subprocess.run(
        [str(dbt), "build", "--project-dir", str(project), "--profiles-dir", str(project)],
        cwd=project,
        capture_output=True,
        text=True,
    )
    con = duckdb.connect(str(db))
    if run.returncode == 0:
        cmp.build_reference(con)
    yield Built(con, run, cmp)
    con.close()


# --------------------------------------------------------------------------------------
# dbt build
# --------------------------------------------------------------------------------------


def test_dbt_build_passes_for_all_16_models(built):
    output = built.dbt.stdout + built.dbt.stderr
    assert built.dbt.returncode == 0, output[-4000:]
    summary = re.search(r"PASS=(\d+) WARN=(\d+) ERROR=(\d+) SKIP=(\d+)", output)
    assert summary, output[-2000:]
    passed, warned, errors, skipped = (int(g) for g in summary.groups())
    assert (errors, skipped) == (0, 0), output[-4000:]
    assert passed >= 16
    assert len(re.findall(r"OK created sql table model", output)) == 16


def test_the_tracked_project_directory_is_not_used(built):
    database = built.con.execute(
        "select path from duckdb_databases() where not internal"
    ).fetchall()
    assert all(str(ROOT / "dbt_project") not in str(row[0]) for row in database)


# --------------------------------------------------------------------------------------
# comparison with the reference
# --------------------------------------------------------------------------------------


def test_allow_list_covers_exactly_the_compared_models(built):
    assert set(KNOWN_DIFFERENCES) == set(built.cmp.KEYS)


@pytest.mark.parametrize("model", sorted(KNOWN_DIFFERENCES))
def test_row_counts_match_the_reference(built, model):
    (generated, reference, matched), _ = built.report(model)
    assert matched == generated, f"{model}: generated keys missing from the reference"
    if model in ROW_COUNT_EXCEPTIONS:
        return
    assert generated == reference == matched


def test_orders_misses_exactly_the_orders_without_items(built):
    (generated, reference, matched), _ = built.report("orders")
    without_items = built.scalar(
        "select count(*) from raw.raw_orders o "
        "where not exists (select 1 from raw.raw_items i where i.order_id = o.id)"
    )
    assert without_items > 0, "the seeds no longer contain orders without items: drop this test"
    assert reference - generated == without_items
    missing_with_items = built.scalar(
        "select count(*) from reference.orders r "
        "where not exists (select 1 from main.orders g where g.order_id = r.order_id) "
        "and exists (select 1 from raw.raw_items i where i.order_id = r.order_id)"
    )
    assert missing_with_items == 0


@pytest.mark.parametrize("model", sorted(KNOWN_DIFFERENCES))
def test_shared_columns_equal_the_reference_except_known_differences(built, model):
    _, differing = built.report(model)
    known = KNOWN_DIFFERENCES[model]
    unexpected = {c: n for c, n in differing.items() if n and c not in known}
    assert not unexpected, f"{model}: columns differ from the reference: {unexpected}"


@pytest.mark.parametrize(
    ("model", "column"),
    sorted((m, c) for m, cols in KNOWN_DIFFERENCES.items() for c in cols),
)
def test_known_differences_really_differ(built, model, column):
    _, differing = built.report(model)
    assert column in differing, f"{model}.{column} is no longer a shared column: fix the allow-list"
    assert differing[column] > 0, (
        f"{model}.{column} now equals the reference. Either the sample mapping was fixed or the "
        f"converter stopped translating it literally ({KNOWN_DIFFERENCES[model][column]})."
    )


@pytest.mark.parametrize(
    ("generated", "reference"),
    [
        ("subtotal", "subtotal_cents"),
        ("subtotal_cents", "subtotal"),
        ("tax_paid", "tax_paid_cents"),
        ("tax_paid_cents", "tax_paid"),
        ("order_total", "order_total_cents"),
        ("order_total_cents", "order_total"),
    ],
)
def test_crossed_order_columns_hold_exactly_the_other_columns_value(built, generated, reference):
    # The difference is the swap and nothing else: each generated column equals the reference's
    # twin column on every row.
    wrong = built.scalar(
        f"select count(*) from main.stg_orders g join reference.stg_orders r using (order_id) "
        f"where round(cast(g.{generated} as double), 4) "
        f"is distinct from round(cast(r.{reference} as double), 4)"
    )
    assert wrong == 0


def test_product_price_is_the_reference_price_in_cents(built):
    wrong = built.scalar(
        "select count(*) from main.stg_products g join reference.stg_products r using (product_id) "
        "where round(cast(g.product_price as double), 4) "
        "is distinct from round(cast(r.product_price as double) * 100, 4)"
    )
    assert wrong == 0


def test_customer_order_number_is_a_global_running_number(built):
    # literal semantics of the mapping (§5): no reset per customer, so the largest number is
    # far beyond any customer's order count; the reference restarts at 1 for each customer
    generated_max = built.scalar("select max(customer_order_number) from main.orders")
    reference_max = built.scalar("select max(customer_order_number) from reference.orders")
    assert generated_max > reference_max
    distinct_numbers = built.scalar("select count(distinct customer_order_number) from main.orders")
    assert distinct_numbers == built.scalar("select count(*) from main.orders")


# --------------------------------------------------------------------------------------
# enriched marts: no reference exists, so invariants against their driving models
# --------------------------------------------------------------------------------------


def unique(built, table: str, *key: str) -> bool:
    cols = ", ".join(key)
    total = built.scalar(f"select count(*) from main.{table}")
    distinct = built.scalar(f"select count(*) from (select distinct {cols} from main.{table})")
    nulls = built.scalar(
        f"select count(*) from main.{table} where " + " or ".join(f"{k} is null" for k in key)
    )
    return total == distinct and nulls == 0 and total > 0


def test_order_item_enriched_has_one_row_per_order_item(built):
    assert unique(built, "order_item_enriched", "order_item_id")
    assert built.scalar("select count(*) from main.order_item_enriched") == built.scalar(
        "select count(*) from main.stg_order_items"
    )


def test_order_financials_has_one_row_per_order_with_items(built):
    assert unique(built, "order_financials", "order_id")
    assert built.scalar("select count(*) from main.order_financials") == built.scalar(
        "select count(distinct order_id) from main.stg_order_items"
    )
    orphans = built.scalar(
        "select count(*) from main.order_financials f "
        "where not exists (select 1 from main.stg_orders o where o.order_id = f.order_id)"
    )
    assert orphans == 0


def test_customer_360_has_one_row_per_customer(built):
    assert unique(built, "customer_360", "customer_id")
    assert built.scalar("select count(*) from main.customer_360") == built.scalar(
        "select count(*) from main.stg_customers"
    )


def test_product_daily_performance_is_unique_per_product_and_day(built):
    assert unique(built, "product_daily_performance", "product_id", "ordered_at_day")
    # every order item is counted once
    assert built.scalar(
        "select sum(units_sold) from main.product_daily_performance"
    ) == built.scalar("select count(*) from main.order_item_enriched")


def test_store_daily_kpis_is_unique_per_location_and_day(built):
    assert unique(built, "store_daily_kpis", "location_id", "ordered_at_day")
    # every order with items is counted once
    assert built.scalar("select sum(orders_count) from main.store_daily_kpis") == built.scalar(
        "select count(*) from main.order_financials"
    )


def test_unique_customers_is_zero_as_the_mapping_literally_says(built):
    # §5: the "first customer" flag compares a variable with the port it was just assigned
    # from, so it is 0 for every non-null key and UNIQUE_CUSTOMERS sums to 0.
    assert built.scalar("select sum(unique_customers) from main.store_daily_kpis") == 0
    assert built.scalar("select sum(orders_count) from main.store_daily_kpis") > 0
