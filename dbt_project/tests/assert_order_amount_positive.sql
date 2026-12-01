-- Singular test: every order must have a strictly positive amount.
-- Returns the offending rows (dbt fails the test if any rows come back).
select
    order_id,
    customer_id,
    amount,
    status
from {{ ref('stg_orders') }}
where amount <= 0
