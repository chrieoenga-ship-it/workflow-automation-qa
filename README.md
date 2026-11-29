# Workflow Automation and QA Testing Framework

![tests](https://github.com/chrieoenga-ship-it/workflow-automation-qa/actions/workflows/tests.yml/badge.svg)

A customer-order processing workflow in Python, plus the automated test suite that proves it behaves correctly when its input is bad and its API is unreliable.

The workflow reads orders from CSV or JSON, validates them, rejects invalid and duplicate records, sends valid orders to a REST API, retries transient failures with exponential back-off, records everything in SQLite, recovers from interrupted runs without creating duplicate orders, and produces CSV and JSON reports. A Streamlit dashboard shows the stored results.

Portfolio project 05 · Chrie Papi · [portfolio](https://chrieoenga-ship-it.github.io/professional-qa-portfolio/projects/workflow-automation.html)

> **Simulated API.** The order API is a local mock (`mock_api/server.py`), scripted to return errors, slow responses and dropped connections on chosen orders. No paid or external service is used, and all data is synthetic.

## Contents
- [Problem statement](#problem-statement)
- [Features](#features)
- [Architecture](#architecture)
- [Technology stack](#technology-stack)
- [Installation (Windows, macOS, Linux)](#installation)
- [Running the workflow](#running-the-workflow)
- [Running the tests](#running-the-tests)
- [Launching the dashboard](#launching-the-dashboard)
- [Database design](#database-design)
- [Error handling](#error-handling)
- [Sample execution](#sample-execution)
- [Results](#results)
- [Project structure](#project-structure)
- [Limitations](#limitations)
- [Future improvements](#future-improvements)

## Problem statement
An online shop receives order batches from several sales channels. The files contain the usual problems: empty fields, impossible quantities, prices with a decimal comma, malformed emails, dates in the wrong format, and the same order sent twice. The fulfilment API that accepts orders is not perfectly reliable either: it sometimes answers 503, rate-limits, drops connections or answers too slowly.

Processing these batches by hand is slow and error-prone. A naive script has worse failure modes:
- it sends bad orders that fail downstream;
- it gives up on the first network error;
- it retries everything, including errors that will never succeed;
- if it crashes halfway, it creates duplicate orders when it is run again.

The goal is a workflow that handles each of these cases deliberately, records what it did, and is covered by tests that show it.

## Features
| Area | What is implemented |
|---|---|
| Ingestion | CSV (UTF-8, BOM tolerated, any column order) and JSON (list or `{"orders": [...]}`); file-level errors (missing file, unsupported format, invalid UTF-8, missing columns, malformed JSON) stop the run cleanly; row-level problems (ragged CSV rows, non-object JSON elements) reject only that row |
| Schema validation | Pydantic model with custom validators: 9 mandatory fields, formats (order ID, email, SKU, ISO currency, ISO country, ISO date) and strict types (no booleans, lists or `"2.5"` for a quantity). All problems on a row are collected |
| Business rules | Quantity 1–100, unit price 0.01–5000.00 with at most 2 decimals, order total ≤ 25,000, accepted currencies and countries, SKU must exist in the catalogue, date not in the future and not before 2024. All configurable in `config/settings.json` |
| Duplicate detection | Same order ID twice in a file; the same order under a new ID (same customer, product, quantity, price and date); and orders already confirmed in an earlier run (skipped, not re-sent) |
| API integration | `requests` client with timeouts; every outcome classified as success, transient (retryable) or permanent |
| Retry and recovery | Exponential back-off (0.2 s, 0.4 s, capped at 2 s) up to 3 attempts; only timeouts, connection errors, 429 and 5xx are retried; 4xx and 422 are never retried; interrupted runs can be resumed |
| Idempotency | Every request carries `Idempotency-Key: <order_id>`. If the API stored an order but the answer was lost (timeout, crash), the next attempt returns the original confirmation instead of a second order |
| Persistence | SQLite: executions, orders, per-execution order history, rejected records, processing events, errors, retry history; 13 SQL integrity checks |
| Logging | Console and one log file per execution (`logs/<execution_id>.log`), with the execution ID on every line |
| Reporting | Execution summary (JSON and Markdown), successful, failed and rejected transactions, retry history, defect and error report, all in CSV and JSON |
| CLI | `run`, `validate`, `resume`, `summary`, `history`, `export`, `check-db`, `test`, `mock-api` |
| Dashboard | Streamlit: KPIs, outcome and error charts, execution history, filterable order and error views, retry analysis, log viewer, CSV/JSON downloads, and a page that runs the workflow |
| CI | GitHub Actions: ruff, then the full test suite on Ubuntu and Windows with Python 3.10 and 3.12, then a workflow run and the integrity checks |

## Architecture
```
            input file (CSV / JSON)
                     │
  1 ingestion ───────┤  file errors → execution "failed"
  2 schema validation│
  3 business rules   ├─ invalid / duplicate rows → rejected_records + errors
  4 duplicate check  │
  5 API processing ──┤  POST /orders  (Idempotency-Key)
  6 retry + recovery │  transient → back-off and retry; permanent → fail now
  7 persistence ─────┤  orders · execution_orders · retry_history · events
  8 reports          │  reports/<execution_id>/*.csv|json|md
                     ▼
                SQLite database  ◄──── Streamlit dashboard (read-only views)
```
Each stage has defined inputs, outputs and error states; see [docs/architecture.md](docs/architecture.md). The order is written as `processing` before the API call and finalised after it. That is what makes recovery possible: after a crash, `resume` knows exactly which orders are unfinished.

## Technology stack
Python 3.10+ · requests · Pydantic 2 · pandas · SQLite (standard library) · Streamlit · Plotly · pytest · pytest-html · ruff · GitHub Actions. The mock API uses only the standard library (`http.server`).

## Installation
Requires Python 3.10 or newer.

**Windows (PowerShell)**
```powershell
git clone https://github.com/chrieoenga-ship-it/workflow-automation-qa.git
cd workflow-automation-qa
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```
If PowerShell refuses to run the activation script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or use `.venv\Scripts\activate.bat` from Command Prompt.

**macOS / Linux**
```bash
git clone https://github.com/chrieoenga-ship-it/workflow-automation-qa.git
cd workflow-automation-qa
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```
`requirements.txt` has the runtime packages only; `requirements-dev.txt` adds pytest, pytest-html and ruff.

### Configuration
Settings live in `config/settings.json` (paths, API timeout, retry policy, business rules) and `config/catalog.json` (the product catalogue). Any of these environment variables override the file. No secrets are needed.

| Variable | Meaning | Default |
|---|---|---|
| `WFQA_DB_PATH` | SQLite database file | `workflow.db` |
| `WFQA_REPORTS_DIR` | report output folder | `reports` |
| `WFQA_LOG_DIR` | log folder | `logs` |
| `WFQA_API_URL` | API base URL, or `embedded` to start the local mock for each run | `embedded` |
| `WFQA_API_TIMEOUT` | request timeout in seconds | `1.0` |
| `WFQA_MAX_ATTEMPTS` | attempts per order (1 disables retries) | `3` |
| `WFQA_BACKOFF_BASE` | first retry delay in seconds | `0.2` |

## Running the workflow
```bash
python -m src.cli run data/input/orders.csv          # full run (starts the mock API automatically)
python -m src.cli validate data/input/orders.csv     # check a file without processing it
python -m src.cli summary                            # summary of the latest execution
python -m src.cli history                            # all executions
python -m src.cli export --format csv --out exports  # export reports of the latest execution
python -m src.cli check-db                           # run the SQL integrity checks
python -m src.cli --help                             # all commands and options
```
**Crash and resume.** `--simulate-interrupt-after N` stops the run as if the process died right after the API accepted the N-th order, before the result was saved:
```bash
python -m src.cli run data/input/orders.csv --simulate-interrupt-after 50   # exit code 3
python -m src.cli resume EXE-...                                            # finishes the run
```
**Against a separately running API**
```bash
python -m src.cli mock-api --port 8085               # terminal 1
python -m src.cli run data/input/orders.csv --api-url http://127.0.0.1:8085   # terminal 2
```
Exit codes: `0` completed · `1` completed with failures (only with `--fail-on-errors`) or validation errors (`validate --strict`) · `2` unusable input file · `3` interrupted · `4` usage error (for example resuming a completed run).

## Running the tests
```bash
python -m pytest                       # all 266 tests
python -m pytest tests/unit            # 176 unit tests, under a second
python -m pytest tests/integration     # 63 tests with the real mock API and SQLite
python -m pytest tests/e2e             # 27 tests: CLI on the full data set, and the dashboard
python -m pytest --html=report.html --self-contained-html   # HTML report
ruff check .                           # code quality
```
The end-to-end test compares all 195 input rows with `data/expected/expected_outcomes.csv`: expected status, error codes and number of API attempts for every row.

## Launching the dashboard
```bash
streamlit run dashboard/app.py
```
It opens at http://localhost:8501 and reads the database configured above. Run the workflow at least once first, or use the dashboard's **Run workflow** page.

## Database design
| Table | One row per | Key columns |
|---|---|---|
| `workflow_executions` | run | status, input SHA-256, counts, retries, duration, resumed_count |
| `orders` | valid order (latest state) | order_id (idempotency key), status, confirmation_id, attempts |
| `execution_orders` | order in a given run | execution_id + order_id, status, attempts, error_code |
| `rejected_records` | rejected input row | row_number, error_codes, raw_record (JSON) |
| `processing_events` | stage event | stage, event (SENT, REJECTED, RETRY_SCHEDULED, SUCCEEDED, …) |
| `errors` | error | category, error_code, field, http_status, retryable |
| `retry_history` | API attempt | attempt, outcome, http_status, delay_before_next, duration |

Schema: [`sql/schema.sql`](sql/schema.sql). Integrity checks (each returns the rows that break a rule, so zero rows means healthy): [`sql/validation_queries.sql`](sql/validation_queries.sql). Examples: succeeded order without a confirmation, a permanent error that was retried, more attempts than the limit, execution counts that don't add up.

## Error handling
| Situation | Behaviour | Code |
|---|---|---|
| File missing, wrong format, not UTF-8, missing columns, malformed JSON | run marked `failed`, error stored, exit code 2 | `E_FILE_NOT_FOUND`, `E_UNSUPPORTED_FORMAT`, `E_ENCODING`, `E_MISSING_COLUMNS`, `E_MALFORMED_JSON`, `E_INVALID_JSON_STRUCTURE` |
| Empty file | run completes with 0 records, warning logged | – |
| Invalid row | rejected with every applicable code, never sent | `E_MISSING_FIELD`, `E_INVALID_*`, `E_UNSUPPORTED_*`, … |
| Duplicate | later copy rejected; already-confirmed orders skipped | `E_DUPLICATE_ORDER_ID`, `E_DUPLICATE_ORDER_CONTENT` |
| Timeout, connection error, 429, 500, 502, 503, 504 | retried with back-off up to the limit | `E_API_TIMEOUT`, `E_API_CONNECTION`, `E_API_RATE_LIMITED`, `E_API_HTTP_5XX` |
| Retry limit reached | order `failed`; eligible again on a later run | `E_RETRY_EXHAUSTED` |
| 400, 401, 404, 409, 422 | order `failed` at once, no retry | `E_API_HTTP_4XX`, `E_API_REJECTED` |
| Success without confirmation ID | treated as a permanent failure | `E_API_BAD_RESPONSE` |
| Crash between API call and save | `resume` re-sends with the same idempotency key and gets the original confirmation | – |
| Input changed before resume | resume refused | `E_INPUT_CHANGED` |

## Sample execution
`data/input/orders.csv` has 195 rows: 150 valid orders and 45 rows with planted problems (documented row by row in [`data/README.md`](data/README.md)). `data/input/api_scenarios.json` scripts the mock API for 15 of the valid orders.
```
$ python -m src.cli run data/input/orders.csv --quiet

Execution EXE-…: COMPLETED
  stage                     in   out  rejected/failed
  ingestion                195   195                0
  schema_validation        195   173               22
  business_rules           173   159               14
  duplicate_detection      159   150                9
  api_processing           150   144                6
  records read 195 | succeeded 144 | failed 6 | rejected 45 | skipped 0 | retries 18
```
The 6 failures are the scripted ones: two orders that get 503 on every attempt, one that times out every time, two 422s and one 400. The 9 orders that hit transient errors recovered within the retry limit. Full output of a real run is in [`reports/sample_run/`](reports/sample_run).

## Results
Measured, not estimated (details in [`reports/tests/test_execution_report.md`](reports/tests/test_execution_report.md)):
- **266 automated tests, 266 passed, 0 failed**: 176 unit, 63 integration, 27 end-to-end (including 12 dashboard tests). They also pass on Python 3.10.
- The sample run matches the expected outcome on **all 195 rows**: 144 succeeded, 6 failed, 45 rejected, 18 retries.
- **13/13** SQL integrity checks pass after a normal run, a re-run and an interrupted-and-resumed run.
- A re-run of the same file sends no confirmed order again: **144 skipped**, and the API's created-order count does not change.
- After a simulated crash, the resumed run ends with the same per-row result. The order caught mid-crash is replayed with its original confirmation, not duplicated.
- 8 defects were found and fixed during development. See [`docs/defect_report.md`](docs/defect_report.md).

## Project structure
```
config/            settings.json, catalog.json
data/input/        orders.csv, orders_sample.json, api_scenarios.json, edge_cases/
data/expected/     expected_outcomes.csv (per row), expected_summary.json
src/               config, ingestion, validation, api_client, retry, workflow, database, reporting, logging_config, cli
mock_api/          server.py: scripted mock of the order API
sql/               schema.sql, validation_queries.sql
tests/             unit/, integration/, e2e/, conftest.py
dashboard/         app.py: Streamlit monitoring dashboard
scripts/           generate_data.py (deterministic data generator)
reports/           sample_run/ (one real run), tests/ (test evidence)
screenshots/       captures of the running dashboard and terminal output
docs/              architecture, test strategy, test plan, test cases, defect report, user guide
.github/workflows/ tests.yml
```

## Limitations
- The API is a local mock. Its failures are scripted per order, so they are reproducible, but real APIs fail in less tidy ways (partial outages, slow degradation, changing rate limits).
- An order whose every attempt timed out is marked `failed`, although the API may have stored it (the "unknown outcome" case). The idempotency key makes a later re-send safe, but there is no automatic reconciliation step that queries the API for the order's real state.
- Duplicate-content detection is exact. Near-duplicates (a typo in a name, a different case in the SKU) are not caught.
- Processing is sequential in one process. SQLite suits this size of batch; parallel workers would need a server database and row locking.
- Retry timings in tests are shortened (0.01 s back-off, 0.3 s timeout) so the suite runs in seconds. The defaults are 0.2 s back-off and a 1 s timeout.
- The dashboard has no authentication and is meant for local use.

## Future improvements
- A reconciliation command that looks up `failed` timeout orders on the API before re-sending.
- Honour the `Retry-After` header on 429 responses; add jitter to back-off.
- A circuit breaker that pauses sending when the API fails many orders in a row.
- Parallel order processing with a bounded worker pool.
- A scheduled run (cron or a GitHub Actions schedule) that picks up new files from an inbox folder.
- Contract tests against an OpenAPI description of the order API.

## License
[MIT](LICENSE)
