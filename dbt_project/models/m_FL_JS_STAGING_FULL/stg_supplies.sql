{{ config(materialized='table') }}

with sq_raw_supplies as (
    select
        id,
        name,
        cost,
        perishable,
        sku
    from {{ source('raw', 'raw_supplies') }}
),

sq_raw_products1 as (
    select
        sku,
        name,
        type,
        price,
        description
    from {{ source('raw', 'raw_products') }}
),

jnr_supplies_products as (
    select
        d.id as id,
        d.name as name,
        d.cost as cost,
        d.perishable as perishable,
        d.sku as sku,
        m.sku as sku1
    from sq_raw_supplies as d
    inner join sq_raw_products1 as m on m.sku = d.sku
),

exp_supplies as (
    select
        id as supply_id,
        name as supply_name,
        cost as supply_cost_cents,
        cost / 100 as supply_cost,
        case when perishable = 'Y' or perishable = '1' then 1 else 0 end as is_perishable,
        sku as product_id
    from jnr_supplies_products
),

final as (
    select
        cast(supply_id as varchar) as supply_id,
        cast(supply_name as varchar) as supply_name,
        cast(supply_cost_cents as decimal(12, 2)) as supply_cost_cents,
        cast(supply_cost as decimal(12, 2)) as supply_cost,
        cast(is_perishable as decimal(1, 0)) as is_perishable,
        cast(product_id as varchar) as product_id
    from exp_supplies
)

select * from final
