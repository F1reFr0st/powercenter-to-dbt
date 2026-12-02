{{ config(materialized='table') }}

with sq_raw_orders as (
    select
        id,
        customer,
        ordered_at,
        store_id,
        subtotal,
        tax_paid,
        order_total
    from {{ source('raw', 'raw_orders') }}
),

exp_orders as (
    select
        id as order_id,
        customer as customer_id,
        store_id as location_id,
        strptime(strftime(ordered_at, '%d-%m-%y'), '%d-%m-%y') as ordered_at_day,
        subtotal / 100 as subtotal,
        tax_paid / 100 as tax_paid,
        order_total / 100 as order_total,
        subtotal as subtotal_cents,
        tax_paid as tax_paid_cents,
        order_total as order_total_cents
    from sq_raw_orders
),

srt_orders as (
    select
        order_id,
        customer_id,
        location_id,
        ordered_at_day,
        subtotal,
        tax_paid,
        order_total,
        subtotal_cents,
        tax_paid_cents,
        order_total_cents
    from exp_orders
),

final as (
    select
        cast(order_id as varchar) as order_id,
        cast(customer_id as varchar) as customer_id,
        cast(location_id as varchar) as location_id,
        cast(ordered_at_day as timestamp) as ordered_at_day,
        cast(subtotal as double) as subtotal_cents,
        cast(tax_paid as double) as tax_paid_cents,
        cast(order_total as decimal(12, 2)) as order_total_cents,
        cast(subtotal_cents as double) as subtotal,
        cast(tax_paid_cents as double) as tax_paid,
        cast(order_total_cents as decimal(12, 2)) as order_total
    from srt_orders
)

select * from final
