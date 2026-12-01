select
    o.order_id,
    o.order_date,
    o.customer_id,
    c.full_name    as customer_name,
    c.country,
    o.status,
    o.amount
from {{ ref('stg_orders') }} o
left join {{ ref('stg_customers') }} c
    on o.customer_id = c.customer_id
