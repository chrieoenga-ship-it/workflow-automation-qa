-- Data-integrity checks. Each query returns the rows that VIOLATE the rule,
-- so a healthy database returns zero rows for every check.
-- Run them with:  python -m src.cli check-db
-- Each check starts with a line "-- name: <CHECK_NAME>".

-- name: SUCCEEDED_WITHOUT_CONFIRMATION
SELECT order_id FROM orders WHERE status = 'succeeded' AND (confirmation_id IS NULL OR confirmation_id = '');

-- name: FAILED_WITHOUT_ERROR_CODE
SELECT order_id FROM orders WHERE status = 'failed' AND (error_code IS NULL OR error_code = '');

-- name: DUPLICATE_CONFIRMATION_IDS
SELECT confirmation_id, COUNT(*) AS n FROM orders
WHERE confirmation_id IS NOT NULL GROUP BY confirmation_id HAVING COUNT(*) > 1;

-- name: ORDER_ATTEMPTS_MISMATCH
SELECT x.execution_id, x.order_id, x.attempts, COUNT(r.id) AS logged
FROM execution_orders x LEFT JOIN retry_history r ON r.order_id = x.order_id AND r.execution_id = x.execution_id
WHERE x.status IN ('succeeded', 'failed')
GROUP BY x.execution_id, x.order_id HAVING x.attempts <> COUNT(r.id);

-- name: ATTEMPTS_ABOVE_LIMIT
-- A resumed run may make one extra reconciliation call per order it resumes.
SELECT r.execution_id, r.order_id, MAX(r.attempt) AS max_attempt, e.max_attempts
FROM retry_history r JOIN workflow_executions e ON e.execution_id = r.execution_id
GROUP BY r.execution_id, r.order_id HAVING MAX(r.attempt) > e.max_attempts + e.resumed_count;

-- name: ATTEMPT_NUMBERS_NOT_SEQUENTIAL
SELECT execution_id, order_id, COUNT(*) AS n, MAX(attempt) AS max_attempt FROM retry_history
GROUP BY execution_id, order_id HAVING COUNT(*) <> MAX(attempt) OR COUNT(DISTINCT attempt) <> COUNT(*);

-- name: RETRIED_PERMANENT_ERRORS
SELECT a.execution_id, a.order_id, a.attempt FROM retry_history a
JOIN retry_history b ON b.execution_id = a.execution_id AND b.order_id = a.order_id AND b.attempt = a.attempt + 1
WHERE a.outcome = 'permanent_error';

-- name: COMPLETED_EXECUTION_COUNTS_MISMATCH
SELECT execution_id, total_records, succeeded + failed + rejected + skipped AS accounted
FROM workflow_executions
WHERE status = 'completed' AND total_records <> succeeded + failed + rejected + skipped;

-- name: ORDERS_STUCK_IN_PROCESSING
SELECT x.order_id, x.execution_id FROM execution_orders x
JOIN workflow_executions e ON e.execution_id = x.execution_id
WHERE x.status = 'processing' AND e.status = 'completed';

-- name: LATEST_STATE_DIFFERS_FROM_HISTORY
SELECT o.order_id FROM orders o
JOIN execution_orders x ON x.execution_id = o.execution_id AND x.order_id = o.order_id
WHERE o.status <> x.status OR COALESCE(o.confirmation_id, '') <> COALESCE(x.confirmation_id, '');

-- name: REJECTED_WITHOUT_ERROR_ROW
SELECT r.execution_id, r.row_number FROM rejected_records r
WHERE NOT EXISTS (SELECT 1 FROM errors e WHERE e.execution_id = r.execution_id AND e.row_number = r.row_number);

-- name: TOTAL_NOT_QUANTITY_TIMES_PRICE
SELECT order_id, quantity, unit_price, total FROM orders
WHERE ABS(CAST(total AS REAL) - quantity * CAST(unit_price AS REAL)) > 0.005;

-- name: ORPHAN_EVENTS
SELECT p.id FROM processing_events p
WHERE NOT EXISTS (SELECT 1 FROM workflow_executions e WHERE e.execution_id = p.execution_id);
