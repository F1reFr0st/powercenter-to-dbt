{{ config(materialized='table') }}

with sq_stg_customers as (
    select
        customer_id,
        customer_name
    from {{ ref('stg_customers') }}
),

sq_stg_orders2 as (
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

agg_orders_by_customer as (
    select
        customer_id,
        count(order_id) as lifetime_orders,
        min(ordered_at_day) as first_order_date,
        max(ordered_at_day) as last_order_date,
        sum(order_total) as lifetime_spend,
        sum(subtotal) as lifetime_spend_pretax,
        sum(tax_paid) as lifetime_tax_paid
    from sq_stg_orders2
    group by customer_id
),

jnr_customers_orders as (
    select
        m.customer_id as customer_id,
        m.customer_name as customer_name,
        d.lifetime_orders as lifetime_orders,
        d.first_order_date as first_order_date,
        d.last_order_date as last_order_date,
        d.lifetime_spend as lifetime_spend,
        d.lifetime_spend_pretax as lifetime_spend_pretax,
        d.lifetime_tax_paid as lifetime_tax_paid
    from agg_orders_by_customer as d
    left join sq_stg_customers as m on m.customer_id = d.customer_id
),

exp_customer_metrics as (
    select
        customer_id,
        customer_name,
        case when (lifetime_orders is null) then 0 else lifetime_orders end as lifetime_orders_cl,
        first_order_date,
        last_order_date,
        case when (lifetime_spend is null) then 0 else lifetime_spend end as lifetime_spend_cl,
        case when (lifetime_spend_pretax is null) then 0 else lifetime_spend_pretax end as lifetime_spend_pretax_cl,
        case when (lifetime_tax_paid is null) then 0 else lifetime_tax_paid end as lifetime_tax_paid_cl,
        case when case when (lifetime_orders is null) then 0 else lifetime_orders end > 1 then 'returning' else 'new' end as customer_type
    from jnr_customers_orders
),

final as (
    select
        cast(customer_id as varchar) as customer_id,
        cast(customer_name as varchar) as customer_name,
        cast(lifetime_orders_cl as double) as lifetime_orders,
        cast(first_order_date as timestamp) as first_order_date,
        cast(last_order_date as timestamp) as last_order_date,
        cast(lifetime_spend_cl as decimal(12, 2)) as lifetime_spend,
        cast(lifetime_spend_pretax_cl as decimal(12, 2)) as lifetime_spend_pretax,
        cast(lifetime_tax_paid_cl as decimal(12, 2)) as lifetime_tax_paid,
        cast(customer_type as varchar) as customer_type
    from exp_customer_metrics
)

select * from final
