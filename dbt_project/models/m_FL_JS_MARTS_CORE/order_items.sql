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

jnr_order_items_orders as (
    select
        d.order_item_id as order_item_id,
        d.order_id as order_id,
        d.product_id as product_id,
        m.ordered_at_day as ordered_at_day
    from sq_stg_order_items as d
    inner join sq_stg_orders as m on m.order_id = d.order_id
),

sq_stg_products1 as (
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
        d.order_item_id as order_item_id,
        d.order_id as order_id,
        d.product_id as product_id,
        d.ordered_at_day as ordered_at_day,
        m.product_name as product_name,
        m.product_type as product_type,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item
    from jnr_order_items_orders as d
    inner join sq_stg_products1 as m on m.product_id = d.product_id
),

sq_stg_supplies1 as (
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
        supply_id,
        supply_name,
        supply_cost_cents,
        supply_cost,
        is_perishable,
        product_id
    from sq_stg_supplies1
),

agg_supplies_by_product as (
    select
        product_id,
        sum(supply_cost) as supply_cost_per_product,
        max(is_perishable) as has_perishable_supply
    from srt_supplies
    group by product_id
),

jnr_add_supply_cost as (
    select
        m.order_item_id as order_item_id,
        m.order_id as order_id,
        d.product_id as product_id,
        m.ordered_at_day as ordered_at_day,
        m.product_name as product_name,
        m.product_type as product_type,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item,
        d.supply_cost_per_product as supply_cost_per_product,
        d.has_perishable_supply as has_perishable_supply
    from agg_supplies_by_product as d
    left join jnr_add_products as m on m.product_id = d.product_id
),

exp_order_items_calc as (
    select
        order_item_id,
        order_id,
        product_id,
        ordered_at_day,
        product_name,
        product_type,
        product_price,
        is_food_item,
        is_drink_item,
        case when (supply_cost_per_product is null) then 0 else supply_cost_per_product end as supply_cost_per_product,
        case when (has_perishable_supply is null) then 0 else has_perishable_supply end as has_perishable_supply
    from jnr_add_supply_cost
),

final as (
    select
        cast(order_item_id as varchar) as order_item_id,
        cast(order_id as varchar) as order_id,
        cast(product_id as varchar) as product_id,
        cast(ordered_at_day as timestamp) as ordered_at_day,
        cast(product_name as varchar) as product_name,
        cast(product_type as varchar) as product_type,
        cast(product_price as decimal(12, 2)) as product_price,
        cast(is_food_item as decimal(1, 0)) as is_food_item,
        cast(is_drink_item as decimal(1, 0)) as is_drink_item,
        cast(supply_cost_per_product as decimal(12, 2)) as supply_cost_per_product,
        cast(has_perishable_supply as decimal(1, 0)) as has_perishable_supply
    from exp_order_items_calc
)

select * from final
