{{ config(materialized='table') }}

with sq_raw_items as (
    select
        id,
        order_id,
        sku
    from {{ source('raw', 'raw_items') }}
),

exp_order_items as (
    select
        id as order_item_id,
        order_id,
        sku as product_id
    from sq_raw_items
),

final as (
    select
        cast(order_item_id as varchar) as order_item_id,
        cast(order_id as varchar) as order_id,
        cast(product_id as varchar) as product_id
    from exp_order_items
)

select * from final
