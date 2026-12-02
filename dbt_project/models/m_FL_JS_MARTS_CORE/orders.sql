{{ config(materialized='table') }}

with sq_stg_supplies2 as (
    select
        supply_id,
        supply_name,
        supply_cost_cents,
        supply_cost,
        is_perishable,
        product_id
    from {{ ref('stg_supplies') }}
),

agg_supplies_by_product2 as (
    select
        product_id,
        sum(supply_cost) as supply_cost_per_product
    from sq_stg_supplies2
    group by product_id
),

sq_stg_order_items1 as (
    select
        order_item_id,
        order_id,
        product_id
    from {{ ref('stg_order_items') }}
),

sq_stg_products2 as (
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

jnr_items_products as (
    select
        m.order_id as order_id,
        m.order_item_id as order_item_id,
        d.product_id as product_id,
        d.product_price as product_price,
        d.is_food_item as is_food_item,
        d.is_drink_item as is_drink_item
    from sq_stg_products2 as d
    inner join sq_stg_order_items1 as m on m.product_id = d.product_id
),

jnr_items_supplies as (
    select
        m.order_id as order_id,
        m.order_item_id as order_item_id,
        m.product_id as product_id,
        m.product_price as product_price,
        m.is_food_item as is_food_item,
        m.is_drink_item as is_drink_item,
        d.supply_cost_per_product as supply_cost_per_product
    from agg_supplies_by_product2 as d
    left join jnr_items_products as m on m.product_id = d.product_id
),

agg_items_by_order as (
    select
        order_id,
        count(*) as items_count,
        sum(product_price) as order_items_subtotal,
        sum(case when (supply_cost_per_product is null) then 0 else supply_cost_per_product end) as order_cost,
        max(is_food_item) as has_food_items,
        max(is_drink_item) as has_drink_items
    from jnr_items_supplies
    group by order_id
),

sq_stg_orders1 as (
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

jnr_orders_items_agg as (
    select
        d.order_id as order_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        m.subtotal_cents as subtotal_cents,
        m.tax_paid_cents as tax_paid_cents,
        m.order_total_cents as order_total_cents,
        m.subtotal as subtotal,
        m.tax_paid as tax_paid,
        m.order_total as order_total,
        d.items_count as items_count,
        d.order_items_subtotal as order_items_subtotal,
        d.order_cost as order_cost,
        d.has_food_items as has_food_items,
        d.has_drink_items as has_drink_items
    from agg_items_by_order as d
    left join sq_stg_orders1 as m on m.order_id = d.order_id
),

exp_orders_calc as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        subtotal_cents / 100 as subtotal_recal,
        tax_paid_cents / 100 as tax_paid_recal,
        order_total_cents / 100 as order_total_recal,
        case when (order_items_subtotal is null) then 0 else order_items_subtotal end as order_items_subtotal_cl,
        case when (order_cost is null) then 0 else order_cost end as order_cost_cl,
        case when (has_food_items is null) then 0 else has_food_items end as has_food_items_cl,
        case when (has_drink_items is null) then 0 else has_drink_items end as has_drink_items_cl
    from jnr_orders_items_agg
),

srt_by_customer as (
    select
        customer_id,
        location_id,
        ordered_at_day,
        order_id,
        subtotal_recal,
        tax_paid_recal,
        order_total_recal,
        order_items_subtotal_cl,
        order_cost_cl,
        has_food_items_cl,
        has_drink_items_cl
    from exp_orders_calc
),

exp_customer_order_num__state as (
    select
        *,
        sum(case when customer_id = customer_id then 0 else 1 end) over (order by customer_id nulls first, ordered_at_day nulls first, order_id nulls first rows unbounded preceding) as v_order_sequence__grp
    from srt_by_customer
),

exp_customer_order_num as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        subtotal_recal as subtotal,
        tax_paid_recal as tax_paid,
        order_total_recal as order_total,
        order_items_subtotal_cl as order_items_subtotal,
        order_cost_cl as order_cost,
        has_food_items_cl as has_food_items,
        has_drink_items_cl as has_drink_items,
        (1 + 1 * (row_number() over (partition by v_order_sequence__grp order by customer_id nulls first, ordered_at_day nulls first, order_id nulls first) - 1)) as customer_order_number
    from exp_customer_order_num__state
),

final as (
    select
        cast(order_id as varchar) as order_id,
        cast(customer_id as varchar) as customer_id,
        cast(location_id as varchar) as location_id,
        cast(ordered_at_day as timestamp) as ordered_at_day,
        cast(subtotal as decimal(12, 2)) as subtotal,
        cast(tax_paid as decimal(12, 2)) as tax_paid,
        cast(order_total as decimal(12, 2)) as order_total,
        cast(order_items_subtotal as decimal(12, 2)) as order_items_subtotal,
        cast(order_cost as decimal(12, 2)) as order_cost,
        cast(has_food_items as decimal(1, 0)) as has_food_items,
        cast(has_drink_items as decimal(1, 0)) as has_drink_items,
        cast(customer_order_number as double) as customer_order_number
    from exp_customer_order_num
)

select * from final
