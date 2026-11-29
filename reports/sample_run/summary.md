# Workflow execution summary: EXE-20261129-004928-4BB9

- Status: **completed**
- Input: `data/input/orders.csv`
- Started: 2026-11-29T00:49:28.780+00:00 | Finished: 2026-11-29T00:49:39.739+00:00 | Duration: 10.951 s
- Max attempts per order: 3 | Resumed: 0 time(s)

| Records read | Succeeded | Failed | Rejected | Skipped (already processed) | Retries |
|---:|---:|---:|---:|---:|---:|
| 195 | 144 | 6 | 45 | 0 | 18 |

Success rate of orders sent to the API: 96.0%

## Errors by code

| Category | Code | Count |
|---|---|---:|
| API_TRANSIENT | E_API_HTTP_5XX | 14 |
| SCHEMA | E_MISSING_FIELD | 7 |
| API_TRANSIENT | E_API_TIMEOUT | 5 |
| DUPLICATE | E_DUPLICATE_ORDER_ID | 5 |
| SCHEMA | E_INVALID_EMAIL | 5 |
| SCHEMA | E_INVALID_TYPE | 5 |
| DUPLICATE | E_DUPLICATE_ORDER_CONTENT | 4 |
| BUSINESS_RULE | E_INVALID_PRICE | 4 |
| BUSINESS_RULE | E_INVALID_QUANTITY | 4 |
| RETRY_EXHAUSTED | E_RETRY_EXHAUSTED | 3 |
| API_PERMANENT | E_API_REJECTED | 2 |
| SCHEMA | E_INVALID_DATE | 2 |
| API_TRANSIENT | E_API_CONNECTION | 1 |
| API_PERMANENT | E_API_HTTP_4XX | 1 |
| API_TRANSIENT | E_API_RATE_LIMITED | 1 |
| BUSINESS_RULE | E_DATE_TOO_OLD | 1 |
| BUSINESS_RULE | E_FUTURE_DATE | 1 |
| SCHEMA | E_INVALID_CURRENCY_FORMAT | 1 |
| SCHEMA | E_INVALID_ORDER_ID | 1 |
| SCHEMA | E_INVALID_SKU_FORMAT | 1 |
| INGESTION | E_MALFORMED_ROW | 1 |
| BUSINESS_RULE | E_ORDER_TOTAL_LIMIT | 1 |
| BUSINESS_RULE | E_UNKNOWN_SKU | 1 |
| BUSINESS_RULE | E_UNSUPPORTED_COUNTRY | 1 |
| BUSINESS_RULE | E_UNSUPPORTED_CURRENCY | 1 |
