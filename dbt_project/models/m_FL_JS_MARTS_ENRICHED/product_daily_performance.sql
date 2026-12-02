{{ config(materialized='table') }}

with sq_stg_order_items as (
    select
        order_item_id,
        order_id,
        product_id
    from {{ ref('stg_order_items') }}
),

sq_stg_orders as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        subtotal_cents,
        tax_paid_cents,
        order_total_cents,
        subtotal,
        tax_paid,
        order_total
    from {{ ref('stg_orders') }}
),

jnr_items_orders as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        m.product_id as product_id,
        d.customer_id as customer_id,
        d.location_id as location_id,
        d.ordered_at_day as ordered_at_day
    from sq_stg_orders as d
    inner join sq_stg_order_items as m on m.order_id = d.order_id
),

sq_stg_products as (
    select
        product_id,
        product_name,
        product_type,
        product_price_cents,
        product_price,
        product_description,
        is_food_item,
        is_drink_item
    from {{ ref('stg_products') }}
),

jnr_add_products as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        m.product_id as product_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        d.product_name as product_name,
        d.product_type as product_type,
        d.product_price as product_price,
        d.is_food_item as is_food_item,
        d.is_drink_item as is_drink_item
    from sq_stg_products as d
    inner join jnr_items_orders as m on m.product_id = d.product_id
),

sq_stg_customers as (
    select
        customer_id,
        customer_name
    from {{ ref('stg_customers') }}
),

jnr_add_customers as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        m.product_id as product_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        m.product_name as product_name,
        m.product_type as product_type,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item,
        d.customer_name as customer_name
    from sq_stg_customers as d
    left join jnr_add_products as m on m.customer_id = d.customer_id
),

sq_stg_locations as (
    select
        location_id,
        location_name,
        opened_date,
        tax_rate,
        region
    from {{ ref('stg_locations') }}
),

jnr_add_locations as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        m.product_id as product_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        m.product_name as product_name,
        m.product_type as product_type,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item,
        m.customer_name as customer_name,
        d.location_name as location_name,
        d.tax_rate as tax_rate,
        d.region as region
    from sq_stg_locations as d
    left join jnr_add_customers as m on m.location_id = d.location_id
),

sq_stg_supplies as (
    select
        supply_id,
        supply_name,
        supply_cost_cents,
        supply_cost,
        is_perishable,
        product_id
    from {{ ref('stg_supplies') }}
),

srt_supplies as (
    select
        product_id,
        supply_cost,
        is_perishable
    from sq_stg_supplies
),

agg_supplies_by_product as (
    select
        product_id,
        sum(supply_cost) as supply_cost_per_product,
        max(is_perishable) as has_perishable_supply
    from srt_supplies
    group by product_id
),

jnr_add_supplies as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        m.product_id as product_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        m.product_name as product_name,
        m.product_type as product_type,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item,
        m.customer_name as customer_name,
        m.location_name as location_name,
        m.tax_rate as tax_rate,
        m.region as region,
        d.supply_cost_per_product as supply_cost_per_product,
        d.has_perishable_supply as has_perishable_supply
    from agg_supplies_by_product as d
    left join jnr_add_locations as m on m.product_id = d.product_id
),

exp_item_calculations as (
    select
        order_item_id,
        order_id,
        product_id,
        customer_id,
        location_id,
        ordered_at_day,
        product_name,
        product_type,
        product_price,
        is_food_item,
        is_drink_item,
        case when (customer_name is null) then 'Unknown' else customer_name end as customer_name,
        case when (location_name is null) then 'Unknown' else location_name end as location_name,
        case when (region is null) then 'Unknown' else region end as region,
        product_price as item_revenue,
        (case when (supply_cost_per_product is null) then 0 else supply_cost_per_product end) as item_cogs,
        product_price - (case when (supply_cost_per_product is null) then 0 else supply_cost_per_product end) as item_gross_profit,
        (case when product_price = 0 then 0 else (product_price - (case when (supply_cost_per_product is null) then 0 else supply_cost_per_product end)) / product_price end) as item_gross_margin_pct,
        product_price * (case when (tax_rate is null) then 0 else tax_rate end) as item_tax_estimate,
        product_price + product_price * (case when (tax_rate is null) then 0 else tax_rate end) as item_total_estimate,
        (case when (has_perishable_supply is null) then 0 else has_perishable_supply end) as has_perishable_supply
    from jnr_add_supplies
),

srt_order_id as (
    select
        order_id,
        order_item_id,
        product_id,
        customer_id,
        customer_name,
        location_id,
        location_name,
        region,
        ordered_at_day,
        product_name,
        product_type,
        product_price,
        is_food_item,
        is_drink_item,
        item_revenue,
        item_cogs,
        item_gross_profit,
        item_gross_margin_pct,
        item_tax_estimate,
        item_total_estimate,
        has_perishable_supply
    from exp_item_calculations
),

srt_before_agg_pdp as (
    select
        product_id,
        product_name,
        product_type,
        ordered_at_day,
        order_item_id,
        item_revenue,
        item_cogs,
        item_gross_profit,
        has_perishable_supply
    from srt_order_id
),

agg_by_product_day as (
    select
        product_id,
        product_name,
        product_type,
        ordered_at_day,
        count(order_item_id) as units_sold,
        sum(item_revenue) as revenue,
        sum(item_cogs) as cogs,
        sum(item_gross_profit) as gross_profit,
        max(has_perishable_supply) as perishable_sales_flag
    from srt_before_agg_pdp
    group by product_id, product_name, product_type, ordered_at_day
),

exp_product_metrics as (
    select
        product_id,
        product_name,
        product_type,
        ordered_at_day,
        units_sold,
        revenue,
        cogs,
        gross_profit,
        perishable_sales_flag,
        case when revenue = 0 then 0 else gross_profit / revenue end as margin_pct
    from agg_by_product_day
),

final as (
    select
        cast(product_id as varchar) as product_id,
        cast(product_name as varchar) as product_name,
        cast(product_type as varchar) as product_type,
        cast(ordered_at_day as timestamp) as ordered_at_day,
        cast(units_sold as double) as units_sold,
        cast(revenue as decimal(12, 2)) as revenue,
        cast(cogs as decimal(12, 2)) as cogs,
        cast(gross_profit as decimal(12, 2)) as gross_profit,
        cast(perishable_sales_flag as decimal(10, 4)) as margin_pct,
        cast(margin_pct as decimal(1, 0)) as perishable_sales_flag
    from exp_product_metrics
)

select * from final
