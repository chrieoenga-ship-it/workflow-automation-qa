# Defect report

Defects found while building and testing this project. All of them were reproduced, fixed and covered by a test, or recorded below as a known limitation.

| ID | Title | Severity | Found by | Status |
|---|---|---|---|---|
| DEF-01 | Re-processing an order rewrote an older execution's results | High | Dashboard review while capturing screenshots | Fixed |
| DEF-02 | Interrupted executions stored zero counts | Medium | Manual CLI run with `--simulate-interrupt-after` | Fixed |
| DEF-03 | Resumed run could not replay an in-flight order idempotently in embedded mode | High | First interrupt-and-resume check | Fixed |
| DEF-04 | Integration suite slow because each mock server took 0.5 s to stop | Low | Test timing review | Fixed |
| DEF-05 | Dashboard sidebar showed a stale execution count after a run | Low | Screenshot review | Fixed |
| DEF-06 | Run workflow page hid skipped orders, so a re-run looked like it did nothing | Medium | Screenshot review | Fixed |
| DEF-07 | Lint: `zip()` without `strict=` in the data generator | Low | ruff (B905) | Fixed |
| DEF-08 | Execution history chart legend overlapped the axis labels | Low | Screenshot review | Fixed |
| TD-01 | Test oracle error: expected 4 retries where the scenario produces 5 | – (test defect) | Failing integration test | Fixed in the test |

---

### DEF-01 · Re-processing an order rewrote an older execution's results
- **Steps:** run `orders.csv` (6 orders fail), run it again (the 6 failed orders are re-sent), open the first execution's Orders page or re-export its reports.
- **Expected:** the first execution still shows 6 failed orders.
- **Actual:** its Orders page showed only `succeeded` orders; the 6 failures had moved to the second execution, and `export` for the first execution produced an empty failed-orders report. The counts in `workflow_executions` were right only because they had been frozen at completion.
- **Cause:** `orders` held one row per order (latest state) with the ID of the last execution that touched it; per-execution views were read from it.
- **Fix:** new table `execution_orders` (execution_id + order_id) written in the same transaction as `orders`; reports, counts, resume logic and the dashboard now read it. New integrity checks `ORDER_ATTEMPTS_MISMATCH` (per execution) and `LATEST_STATE_DIFFERS_FROM_HISTORY`.
- **Tests:** `test_history_of_an_earlier_execution_is_preserved`, `test_restarting_an_order_resets_error`, and the second-run e2e test now checks the first execution's 6 failures.

### DEF-02 · Interrupted executions stored zero counts
- **Steps:** `run orders.csv --simulate-interrupt-after 40`, then `history`.
- **Expected:** the interrupted execution shows the 39 orders already saved and the 45 rejected rows.
- **Actual:** `succeeded 0 | failed 0 | rejected 0`, because counts were written only on completion.
- **Fix:** `_store_counts()` runs on interruption as well as completion.
- **Tests:** `test_interrupted_run_resumes_without_duplicate_orders` asserts 2 succeeded after interrupting at the third order.

### DEF-03 · Resumed run could not replay an in-flight order idempotently (embedded mode)
- **Steps:** interrupt a run after the API accepted an order but before it was saved, then `resume` from a new process.
- **Expected:** the API recognises the idempotency key and returns the original confirmation (`duplicate=true`), as a real API with durable storage would.
- **Actual:** the embedded mock kept accepted orders in memory only, so a new process started with an empty store and would have created the order a second time.
- **Fix:** the mock can persist accepted orders to a state file; in embedded mode the workflow keeps one next to the database.
- **Tests:** `test_accepted_orders_survive_restart_with_state_file`; e2e `test_interrupt_and_resume_reach_the_same_result` asserts at least one idempotent replay; the integration resume test asserts the API created each order exactly once.

### DEF-04 · Slow integration suite
- **Actual:** 62 integration tests took 26.2 s, mostly waiting for `serve_forever()`'s default 0.5 s shutdown poll on each mock server.
- **Fix:** `poll_interval=0.05`. Measured afterwards: 63 integration tests in 4.8 s.

### DEF-05 · Stale execution count in the dashboard sidebar
- **Actual:** after **Run workflow**, the sidebar still said "0 execution(s) stored", because Streamlit had drawn it before the run.
- **Fix:** `st.rerun()` after the run; the result is kept in session state. Covered by `test_run_workflow_page_processes_a_file`.

### DEF-06 · Skipped orders hidden on the Run workflow page
- **Actual:** re-running `orders.csv` showed Succeeded 0, Failed 6, Rejected 45, which looks like 144 orders vanished. They had correctly been skipped as already confirmed, but the page didn't show that.
- **Fix:** added a Skipped card, and the stage table column is now labelled "rejected or failed".

### DEF-07 · Lint finding
`zip(picks, plan)` would silently drop scenarios if the lists had different lengths. Changed to `zip(..., strict=True)`.

### DEF-08 · Chart legend overlapped the axis labels
- **Actual:** on Execution history, the "Records per execution" legend sat under the chart, on top of the rotated execution IDs, so both were unreadable.
- **Fix:** the legend now sits to the right of the plot. Checked again in a new screenshot (`screenshots/02_execution_history.png`).

### TD-01 · Test oracle error
`test_counts_for_mixed_input` expected 4 retries. The scenarios produce 2 (503, 503, ok) + 2 (503 every time) + 1 (429, ok) = 5. The code was right; the expectation was corrected.

---

## Known limitations (not fixed, by decision)
| Item | Why it stays |
|---|---|
| A timeout on every attempt marks the order `failed`, although the API may have stored it | Needs a reconciliation call (look up the order before re-sending). The idempotency key already makes a later re-send safe. Listed under future improvements |
| Duplicate-content detection is exact-match | Fuzzy matching risks rejecting genuine repeat orders; it needs a business decision |
| Sequential processing | Adequate for the batch size; parallelism would need a server database |

## Simulated API defects found by the workflow
The sample run reports 6 failed orders. These are the scripted API failures (`data/input/api_scenarios.json`), not defects in this project. Each is recorded with its error code in `reports/sample_run/failed_orders.csv` and in the errors report.
