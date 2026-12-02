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

agg_items_by_order as (
    select
        order_id,
        count(order_item_id) as item_lines,
        sum(item_revenue) as item_revenue,
        sum(item_cogs) as order_cogs,
        sum(item_gross_profit) as order_gross_profit,
        sum(is_food_item) as food_item_lines,
        sum(is_drink_item) as drink_item_lines
    from srt_order_id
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
        m.order_id as order_id,
        m.customer_id as customer_id,
        m.location_id as location_id,
        m.ordered_at_day as ordered_at_day,
        m.subtotal as subtotal,
        m.tax_paid as tax_paid,
        m.order_total as order_total,
        d.item_lines as item_lines,
        d.item_revenue as item_revenue,
        d.order_cogs as order_cogs,
        d.order_gross_profit as order_gross_profit,
        d.food_item_lines as food_item_lines,
        d.drink_item_lines as drink_item_lines
    from agg_items_by_order as d
    left join sq_stg_orders1 as m on m.order_id = d.order_id
),

exp_order_financials as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        subtotal as order_subtotal,
        tax_paid as order_tax_paid,
        order_total,
        (case when (item_lines is null) then 0 else item_lines end) as item_lines,
        (case when (item_revenue is null) then 0 else item_revenue end) as item_revenue,
        (case when (order_cogs is null) then 0 else order_cogs end) as order_cogs,
        (case when (order_gross_profit is null) then 0 else order_gross_profit end) as order_gross_profit,
        case when (case when (item_revenue is null) then 0 else item_revenue end) = 0 then 0 else (case when (order_gross_profit is null) then 0 else order_gross_profit end) / (case when (item_revenue is null) then 0 else item_revenue end) end as order_gross_margin_pct,
        case when subtotal = 0 then 0 else tax_paid / subtotal end as effective_tax_rate,
        (case when (food_item_lines is null) then 0 else food_item_lines end) as food_item_lines,
        (case when (drink_item_lines is null) then 0 else drink_item_lines end) as drink_item_lines,
        case when (case when (item_lines is null) then 0 else item_lines end) = 0 then 0 else (case when (food_item_lines is null) then 0 else food_item_lines end) / (case when (item_lines is null) then 0 else item_lines end) end as food_share_of_lines,
        case when (case when (item_lines is null) then 0 else item_lines end) = 0 then 0 else (case when (drink_item_lines is null) then 0 else drink_item_lines end) / (case when (item_lines is null) then 0 else item_lines end) end as drink_share_of_lines
    from jnr_orders_items_agg
),

srt_for_customer_seq as (
    select
        customer_id,
        ordered_at_day,
        order_id,
        location_id,
        order_subtotal,
        order_tax_paid,
        order_total,
        item_lines,
        item_revenue,
        order_cogs,
        order_gross_profit,
        order_gross_margin_pct,
        effective_tax_rate,
        food_item_lines,
        drink_item_lines,
        food_share_of_lines,
        drink_share_of_lines
    from exp_order_financials
),

exp_customer_order_num__state as (
    select
        *,
        sum(case when customer_id = customer_id then 0 else 1 end) over (order by customer_id nulls last, ordered_at_day nulls last, order_id nulls last rows unbounded preceding) as v_order_sequence__grp
    from srt_for_customer_seq
),

exp_customer_order_num as (
    select
        customer_id,
        ordered_at_day,
        order_id,
        location_id,
        order_subtotal,
        order_tax_paid,
        order_total,
        item_lines,
        item_revenue,
        order_cogs,
        order_gross_profit,
        order_gross_margin_pct,
        effective_tax_rate,
        food_item_lines,
        drink_item_lines,
        food_share_of_lines,
        drink_share_of_lines,
        (1 + 1 * (row_number() over (partition by v_order_sequence__grp order by customer_id nulls last, ordered_at_day nulls last, order_id nulls last) - 1)) as customer_order_number
    from exp_customer_order_num__state
),

srt_before_router as (
    select
        customer_id,
        ordered_at_day,
        order_id,
        location_id,
        order_subtotal,
        order_tax_paid,
        order_total,
        item_lines,
        item_revenue,
        order_cogs,
        order_gross_profit,
        order_gross_margin_pct,
        effective_tax_rate,
        food_item_lines,
        drink_item_lines,
        food_share_of_lines,
        drink_share_of_lines,
        customer_order_number
    from exp_customer_order_num
),

rtr_order_value_band__high_value as (
    select
        customer_id as customer_id1,
        ordered_at_day as ordered_at_day1,
        order_id as order_id1,
        location_id as location_id1,
        order_subtotal as order_subtotal1,
        order_tax_paid as order_tax_paid1,
        order_total as order_total1,
        item_lines as item_lines1,
        item_revenue as item_revenue1,
        order_cogs as order_cogs1,
        order_gross_profit as order_gross_profit1,
        order_gross_margin_pct as order_gross_margin_pct1,
        effective_tax_rate as effective_tax_rate1,
        food_item_lines as food_item_lines1,
        drink_item_lines as drink_item_lines1,
        food_share_of_lines as food_share_of_lines1,
        drink_share_of_lines as drink_share_of_lines1,
        customer_order_number as customer_order_number1
    from srt_before_router
    where order_total >= 50
),

rtr_order_value_band__standard as (
    select
        customer_id as customer_id3,
        ordered_at_day as ordered_at_day3,
        order_id as order_id3,
        location_id as location_id3,
        order_subtotal as order_subtotal3,
        order_tax_paid as order_tax_paid3,
        order_total as order_total3,
        item_lines as item_lines3,
        item_revenue as item_revenue3,
        order_cogs as order_cogs3,
        order_gross_profit as order_gross_profit3,
        order_gross_margin_pct as order_gross_margin_pct3,
        effective_tax_rate as effective_tax_rate3,
        food_item_lines as food_item_lines3,
        drink_item_lines as drink_item_lines3,
        food_share_of_lines as food_share_of_lines3,
        drink_share_of_lines as drink_share_of_lines3,
        customer_order_number as customer_order_number3
    from srt_before_router
    where order_total < 50
),

exp_high_band as (
    select
        customer_id1 as customer_id,
        ordered_at_day1 as ordered_at_day,
        order_id1 as order_id,
        location_id1 as location_id,
        order_subtotal1 as order_subtotal,
        order_tax_paid1 as order_tax_paid,
        order_total1 as order_total,
        item_lines1 as item_lines,
        item_revenue1 as item_revenue,
        order_cogs1 as order_cogs,
        order_gross_profit1 as order_gross_profit,
        order_gross_margin_pct1 as order_gross_margin_pct,
        effective_tax_rate1 as effective_tax_rate,
        food_item_lines1 as food_item_lines,
        drink_item_lines1 as drink_item_lines,
        food_share_of_lines1 as food_share_of_lines,
        drink_share_of_lines1 as drink_share_of_lines,
        'HIGH' as order_value_band,
        customer_order_number1 as customer_order_number
    from rtr_order_value_band__high_value
),

exp_std_band as (
    select
        customer_id3 as customer_id,
        ordered_at_day3 as ordered_at_day,
        order_id3 as order_id,
        location_id3 as location_id,
        order_subtotal3 as order_subtotal,
        order_tax_paid3 as order_tax_paid,
        order_total3 as order_total,
        item_lines3 as item_lines,
        item_revenue3 as item_revenue,
        order_cogs3 as order_cogs,
        order_gross_profit3 as order_gross_profit,
        order_gross_margin_pct3 as order_gross_margin_pct,
        effective_tax_rate3 as effective_tax_rate,
        food_item_lines3 as food_item_lines,
        drink_item_lines3 as drink_item_lines,
        food_share_of_lines3 as food_share_of_lines,
        drink_share_of_lines3 as drink_share_of_lines,
        'STANDARD' as order_value_band,
        customer_order_number3 as customer_order_number
    from rtr_order_value_band__standard
),

un_order_bands as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        order_subtotal,
        order_tax_paid,
        order_total,
        item_lines,
        item_revenue,
        order_cogs,
        order_gross_profit,
        order_gross_margin_pct,
        effective_tax_rate,
        food_item_lines,
        drink_item_lines,
        food_share_of_lines,
        drink_share_of_lines,
        customer_order_number,
        order_value_band
    from exp_high_band
    union all
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        order_subtotal,
        order_tax_paid,
        order_total,
        item_lines,
        item_revenue,
        order_cogs,
        order_gross_profit,
        order_gross_margin_pct,
        effective_tax_rate,
        food_item_lines,
        drink_item_lines,
        food_share_of_lines,
        drink_share_of_lines,
        customer_order_number,
        order_value_band
    from exp_std_band
),

srt_before_agg as (
    select
        location_id,
        order_id,
        customer_id,
        ordered_at_day,
        order_total,
        order_subtotal,
        order_tax_paid,
        order_cogs,
        order_gross_profit,
        order_value_band
    from un_order_bands
),

srt_for_distinct_customer as (
    select
        location_id,
        ordered_at_day,
        customer_id,
        order_id,
        order_total,
        order_subtotal,
        order_tax_paid,
        order_cogs,
        order_gross_profit,
        order_value_band
    from srt_before_agg
),

exp_mark_first_customer as (
    select
        location_id,
        ordered_at_day,
        customer_id,
        order_id,
        order_total,
        order_subtotal,
        order_tax_paid,
        order_cogs,
        order_gross_profit,
        order_value_band,
        (case when location_id = location_id and ordered_at_day = ordered_at_day and customer_id = customer_id then 0 else 1 end) as is_first_customer
    from srt_for_distinct_customer
),

agg_by_location_day as (
    select
        location_id,
        ordered_at_day,
        count(order_id) as orders_count,
        sum(is_first_customer) as unique_customers,
        sum(order_total) as revenue_total,
        sum(order_subtotal) as subtotal_total,
        sum(order_tax_paid) as tax_total,
        sum(order_cogs) as cogs_total,
        sum(order_gross_profit) as gross_profit_total,
        sum(case when order_value_band = 'HIGH' then 1 else 0 end) as high_value_orders
    from exp_mark_first_customer
    group by location_id, ordered_at_day
),

exp_store_kpis as (
    select
        location_id,
        ordered_at_day,
        orders_count,
        unique_customers,
        revenue_total,
        subtotal_total,
        tax_total,
        cogs_total,
        gross_profit_total,
        high_value_orders,
        case when subtotal_total = 0 then 0 else gross_profit_total / subtotal_total end as gross_margin_pct,
        case when orders_count = 0 then 0 else revenue_total / orders_count end as avg_order_value,
        case when orders_count = 0 then 0 else high_value_orders / orders_count end as high_value_orders_pct
    from agg_by_location_day
),

sq_stg_locations1 as (
    select
        location_id,
        location_name,
        opened_date,
        tax_rate,
        region
    from {{ ref('stg_locations') }}
),

jnr_add_location_info as (
    select
        m.location_id as location_id,
        d.location_name as location_name,
        d.region as region,
        m.ordered_at_day as ordered_at_day,
        m.orders_count as orders_count,
        m.unique_customers as unique_customers,
        m.revenue_total as revenue_total,
        m.subtotal_total as subtotal_total,
        m.tax_total as tax_total,
        m.cogs_total as cogs_total,
        m.gross_profit_total as gross_profit_total,
        m.gross_margin_pct as gross_margin_pct,
        m.avg_order_value as avg_order_value,
        m.high_value_orders as high_value_orders,
        m.high_value_orders_pct as high_value_orders_pct
    from sq_stg_locations1 as d
    left join exp_store_kpis as m on m.location_id = d.location_id
),

fil_locs as (
    select
        location_id,
        location_name,
        region,
        ordered_at_day,
        orders_count,
        unique_customers,
        revenue_total,
        subtotal_total,
        tax_total,
        cogs_total,
        gross_profit_total,
        gross_margin_pct,
        avg_order_value,
        high_value_orders,
        high_value_orders_pct
    from jnr_add_location_info
    where not (location_id is null)
),

final as (
    select
        cast(location_id as varchar) as location_id,
        cast(location_name as varchar) as location_name,
        cast(region as varchar) as region,
        cast(ordered_at_day as timestamp) as ordered_at_day,
        cast(orders_count as double) as orders_count,
        cast(unique_customers as double) as unique_customers,
        cast(revenue_total as decimal(12, 2)) as revenue_total,
        cast(subtotal_total as decimal(12, 2)) as subtotal_total,
        cast(tax_total as decimal(12, 2)) as tax_total,
        cast(cogs_total as decimal(12, 2)) as cogs_total,
        cast(gross_profit_total as decimal(12, 2)) as gross_profit_total,
        cast(gross_margin_pct as decimal(10, 4)) as gross_margin_pct,
        cast(avg_order_value as decimal(12, 2)) as avg_order_value,
        cast(high_value_orders as double) as high_value_orders,
        cast(high_value_orders_pct as decimal(10, 4)) as high_value_orders_pct
    from fil_locs
)

select * from final
