select
    cast(customer_id as integer)          as customer_id,
    first_name,
    last_name,
    first_name || ' ' || last_name        as full_name,
    nullif(trim(email), '')               as email,
    upper(country)                        as country,
    cast(signup_date as date)             as signup_date
from {{ ref('raw_customers') }}
