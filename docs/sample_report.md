# AI Data Quality Report

- **Run at:** 2026-12-01 09:08:46 UTC
- **Tests run:** 12
- **Failed:** 5
- **Warnings:** 2

## [MEDIUM] accepted_values_stg_orders_status__pending__shipped__completed__cancelled__returned

**Unexpected values in stg_orders.status**

- **Model / column:** stg_orders / status
- **Bad rows:** 1
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** The source started sending values outside the agreed domain (e.g. different casing or a new status code). Example failing rows: [{"value_field": "complete", "n_records": 1}]

**Impact:** Downstream models built on stg_orders may report wrong numbers.

**Suggested fix:** Normalize values in staging (map aliases to canonical codes) and confirm any genuinely new values with the source team before adding them to accepted_values.

## [MEDIUM] assert_order_amount_positive

**Custom test assert_order_amount_positive failed**

- **Model / column:** stg_orders / None
- **Bad rows:** 2
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** A business rule encoded in a singular test returned rows. Example failing rows: [{"order_id": 1012, "customer_id": 3, "amount": -120.0, "status": "completed"}, {"order_id": 1017, "customer_id": 7, "amount": 0.0, "status": "completed"}]

**Impact:** Downstream models built on stg_orders may report wrong numbers.

**Suggested fix:** Inspect the failing rows and fix the upstream logic or data.

## [HIGH] not_null_stg_orders_customer_id

**Null values in stg_orders.customer_id**

- **Model / column:** stg_orders / customer_id
- **Bad rows:** 1
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** Rows arrived without a value for customer_id. Usually an upstream extraction or mapping issue, or a column that is optional in the source but required downstream. Example failing rows: [{"order_id": 1013, "customer_id": null, "order_date": "2024-07-07", "amount": 88.0, "status": "shipped", "raw_status": "shipped"}]

**Impact:** Downstream models built on stg_orders may report wrong numbers.

**Suggested fix:** Trace the rows back to the source extract, fix the mapping, and quarantine null rows instead of loading them into marts.

## [MEDIUM] relationships_stg_orders_customer_id__customer_id__ref_stg_customers_

**Orphan foreign keys in stg_orders.customer_id**

- **Model / column:** stg_orders / customer_id
- **Bad rows:** 1
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** Some customer_id values have no matching parent record. Either the parent table loaded late/partially, or the child contains invalid IDs. Example failing rows: [{"from_field": 42}]

**Impact:** Downstream models built on stg_orders may report wrong numbers.

**Suggested fix:** Check load order (load parents first), backfill missing parent rows, and route orphans to a quarantine table.

## [HIGH] unique_stg_orders_order_id

**Duplicate keys in stg_orders.order_id**

- **Model / column:** stg_orders / order_id
- **Bad rows:** 1
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** The source delivered more than one row for the same order_id. Typical causes are re-sent/late-arriving records, a missing dedup step, or a fan-out join. Example failing rows: [{"unique_field": 1015, "n_records": 2}]

**Impact:** Downstream models built on stg_orders may report wrong numbers.

**Suggested fix:** Deduplicate in staging with row_number() over (partition by order_id order by <loaded_at> desc) and keep rn = 1; raise the duplicate with the source owner.

## [LOW] not_null_fct_orders_customer_name

**Null values in fct_orders.customer_name**

- **Model / column:** fct_orders / customer_name
- **Bad rows:** 2
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** Rows arrived without a value for customer_name. Usually an upstream extraction or mapping issue, or a column that is optional in the source but required downstream. Example failing rows: [{"order_id": 1013, "order_date": "2024-07-07", "customer_id": null, "customer_name": null, "country": null, "status": "shipped", "amount": 88.0}, {"order_id": 1014, "order_date": "2024-07-07", "customer_id": 42, "customer_name": null, "country": null, "status": "completed", "amount": 640.0}]

**Impact:** Downstream models built on fct_orders may report wrong numbers.

**Suggested fix:** Trace the rows back to the source extract, fix the mapping, and quarantine null rows instead of loading them into marts.

## [LOW] not_null_stg_customers_email

**Null values in stg_customers.email**

- **Model / column:** stg_customers / email
- **Bad rows:** 1
- **Diagnosed by:** offline-rules (confidence 40%)

**Root cause:** Rows arrived without a value for email. Usually an upstream extraction or mapping issue, or a column that is optional in the source but required downstream. Example failing rows: [{"customer_id": 8, "first_name": "Ananya", "last_name": "Reddy", "full_name": "Ananya Reddy", "email": null, "country": "IN", "signup_date": "2024-05-17"}]

**Impact:** Downstream models built on stg_customers may report wrong numbers.

**Suggested fix:** Trace the rows back to the source extract, fix the mapping, and quarantine null rows instead of loading them into marts.

