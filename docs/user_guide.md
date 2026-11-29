# User guide

## 1. Install
Follow the installation section of the [README](../README.md#installation). Everything below runs from the project folder with the virtual environment active.

## 2. Prepare an input file
CSV or JSON with these fields (CSV header names must match; column order doesn't matter, and extra columns are ignored):

| Field | Format | Example |
|---|---|---|
| order_id | `ORD-` + 6 digits | `ORD-000123` |
| customer_name | 2–100 characters | `Amara Novak` |
| customer_email | email address | `amara.novak@example.com` |
| product_sku | 3 letters, dash, 4 digits, in `config/catalog.json` | `KBD-1001` |
| quantity | whole number 1–100 | `4` |
| unit_price | number 0.01–5000.00, up to 2 decimals, dot as separator | `49.90` |
| currency | EUR, USD or GBP | `EUR` |
| order_date | `YYYY-MM-DD`, not in the future, not before 2024-01-01 | `2026-10-15` |
| country | 2-letter code from the accepted list | `FR` |

JSON can be a list of order objects or `{"orders": [...]}`. Check a file before processing it:
```bash
python -m src.cli validate my_orders.csv
```

## 3. Run
```bash
python -m src.cli run my_orders.csv
```
The console shows log lines and then a stage table and totals. Reports are written to `reports/<execution_id>/`; the log is in `logs/<execution_id>.log`.

| Report | Contents |
|---|---|
| `summary.json`, `summary.md` | totals, success rate, errors by category and code |
| `successful_orders.csv/.json` | accepted orders with confirmation IDs and attempt counts |
| `failed_orders.csv/.json` | orders the API did not accept, with the final error |
| `rejected_records.csv/.json` | input rows not sent, with all reasons and the original row |
| `retry_history.csv/.json` | every API attempt: outcome, HTTP status, delay before the next attempt |
| `errors.csv/.json` | defect and error report: every validation and API error |

## 4. Read the results
- **Rejected** rows need fixing at the source. `rejected_records.csv` says what is wrong with each.
- **Failed** orders were valid but not accepted by the API. `E_RETRY_EXHAUSTED` means a transient problem persisted, so run the file again later: confirmed orders are skipped and only failed ones are re-sent. `E_API_REJECTED` or `E_API_HTTP_4XX` means the API refused the order, and re-sending won't help.
- **Skipped** orders were already confirmed in an earlier run and were not sent again.

## 5. If a run stops
If a run was interrupted (crash, power cut, or `--simulate-interrupt-after`):
```bash
python -m src.cli history                 # find the execution with status "interrupted"
python -m src.cli resume EXE-20261129-...
```
Resume refuses if the input file changed. Orders that were in flight are re-sent with the same idempotency key, so the API returns the original confirmation instead of creating a duplicate.

## 6. Dashboard
```bash
streamlit run dashboard/app.py
```
| Page | Use it to |
|---|---|
| Overview | see one execution's status, KPIs, outcome chart, errors by category and code, and events by stage |
| Run workflow | process one of the sample files from the browser (optionally simulating a crash) |
| Execution history | compare runs; download the history as CSV |
| Orders | filter orders by status or country, search by ID or email; see rejected rows; download CSV |
| Error log | filter errors by category or code, search messages; read the execution's log file |
| Retry history | see which orders needed retries and why; attempt distribution |
| Reports | download every report as CSV or JSON |

Pick the execution in the sidebar. The dashboard only reads the database (except on **Run workflow**).

## 7. Maintenance
- `python -m src.cli check-db` runs the 13 integrity checks. Every line should say PASS.
- Change business rules or retry settings in `config/settings.json`, or with the `WFQA_*` environment variables.
- `python scripts/generate_data.py` regenerates the sample data and expected outcomes (deterministic).
- `python scripts/build_test_cases.py` regenerates `docs/test_cases.md` from the test suite.
- Delete `workflow.db` and `workflow.mock_api_state.json` to start from an empty history.

## 8. Troubleshooting
| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: src` | run commands from the project folder, as `python -m src.cli …` |
| `E_ENCODING` | save the file as UTF-8 (in Excel: *CSV UTF-8*) |
| `E_MISSING_COLUMNS` | the header must contain all 9 field names |
| PowerShell won't activate the venv | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, or use `activate.bat` |
| Dashboard says no executions | run the workflow once, or check that `WFQA_DB_PATH` points to the same database |
