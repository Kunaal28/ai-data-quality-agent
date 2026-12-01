-- Light cleanup only: we deliberately do NOT fix data issues here,
-- so dbt tests can catch them and the AI agent can diagnose them.
select
    cast(order_id as integer)        as order_id,
    cast(customer_id as integer)     as customer_id,
    cast(order_date as date)         as order_date,
    cast(amount as double)           as amount,
    lower(trim(status))              as status,
    status                           as raw_status
from {{ ref('raw_orders') }}
