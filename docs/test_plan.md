# Test plan

| Item | Detail |
|---|---|
| Project | Workflow Automation and QA Testing Framework (portfolio project 05) |
| Owner | Chrie Papi |
| Test items | `src/` (ingestion, validation, api_client, retry, workflow, database, reporting, cli), `mock_api/server.py`, `dashboard/app.py`, `sql/` |
| Approach | see [test_strategy.md](test_strategy.md) |
| Test cases | see [test_cases.md](test_cases.md) (generated from the suite) |
| Environments | local Linux (Python 3.13 and a fresh Python 3.10 install); GitHub Actions: Ubuntu and Windows × Python 3.10 and 3.12 |
| Tools | pytest, pytest-html, `streamlit.testing`, `unittest.mock`, ruff, SQLite |

## Features to be tested
1. CSV and JSON ingestion, including empty, malformed and wrongly encoded files.
2. Schema validation of all 9 fields, and the business rules.
3. Duplicate detection in a file and across runs.
4. API client: response classification, timeouts, connection errors.
5. Retry policy: back-off, limit, retryable versus permanent.
6. Idempotency and duplicate-transaction prevention.
7. Persistence in all 7 tables, and the integrity checks.
8. Interrupt and resume.
9. Reports (summary, successful, failed, rejected, retry history, errors) in CSV and JSON.
10. CLI commands and exit codes.
11. Dashboard pages, filters and the Run workflow page.

## Schedule (as executed)
| Step | Activity | Result |
|---|---|---|
| 1 | Unit tests written with each module | 176 tests |
| 2 | Integration tests against the mock API and SQLite | 63 tests |
| 3 | E2E tests on the CLI and the full data set | 15 tests |
| 4 | Manual exploratory runs (re-run, crash and resume, malformed files) | 2 defects found (DEF-02, DEF-03) |
| 5 | Static analysis with ruff; review of test timings | 2 defects found (DEF-07, DEF-04) |
| 6 | Dashboard review while capturing screenshots | 4 defects found (DEF-01, DEF-05, DEF-06, DEF-08) |
| 7 | Dashboard tests with `streamlit.testing` | 12 tests |
| 8 | Regression run after fixes, Python 3.13 and 3.10 | 266/266 passed on both |
| 9 | CI on GitHub Actions (Ubuntu and Windows) | see the README badge and the Actions tab |

## Pass/fail criteria
A test passes when all its assertions hold. The run passes when every test passes. Any failure blocks publication until it is fixed or recorded as a known limitation with a reason.

## Deliverables
Test strategy, this plan, test cases, defect report, `reports/tests/` (JUnit XML, HTML report, console output, execution report), screenshots of the test run.
