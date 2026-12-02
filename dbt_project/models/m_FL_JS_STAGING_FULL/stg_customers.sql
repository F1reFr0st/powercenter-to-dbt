{{ config(materialized='table') }}

with sq_raw_customers as (
    select
        id,
        name
    from {{ source('raw', 'raw_customers') }}
),

final as (
    select
        cast(id as varchar) as customer_id,
        cast(name as varchar) as customer_name
    from sq_raw_customers
)

select * from final
