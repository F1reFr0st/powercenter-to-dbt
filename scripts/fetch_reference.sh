#!/usr/bin/env bash
# Download the public dbt-labs/jaffle-shop seeds and models used as the comparison reference.
# Nothing here is committed: reference/ is git-ignored.
set -euo pipefail
cd "$(dirname "$0")/.."
BASE=https://raw.githubusercontent.com/dbt-labs/jaffle-shop/main
mkdir -p reference/seeds reference/models/staging reference/models/marts
for t in raw_customers raw_items raw_orders raw_products raw_stores raw_supplies; do
  [ -s "reference/seeds/$t.csv" ] || curl -sSfL -o "reference/seeds/$t.csv" "$BASE/seeds/jaffle-data/$t.csv"
done
for m in stg_customers stg_locations stg_order_items stg_orders stg_products stg_supplies; do
  curl -sSfL -o "reference/models/staging/$m.sql" "$BASE/models/staging/$m.sql"
done
for m in customers locations order_items orders products supplies; do
  curl -sSfL -o "reference/models/marts/$m.sql" "$BASE/models/marts/$m.sql"
done
curl -sSfL -o reference/models/staging/__sources.yml "$BASE/models/staging/__sources.yml"
echo "reference downloaded to reference/"
