# Screenshots

All images are captures of the running software on 29 November 2026. None of them were edited.

| File | What it shows | How it was captured |
|---|---|---|
| `01_dashboard_overview.png` | Overview of the 195-row sample run: 144 succeeded, 6 failed, 45 rejected, 18 retries, errors by category and code, events per stage | Streamlit dashboard, headless Chromium |
| `02_execution_history.png` | Five executions: the full run, a JSON run that was interrupted and resumed, a re-run from the command line (144 skipped), an unusable file (failed), and a re-run started from the dashboard's Run workflow page | Streamlit dashboard |
| `03_failed_orders.png` | Orders page filtered to the 6 failed orders, plus the rejected input rows | Streamlit dashboard |
| `04_error_log.png` | Error log viewer for the sample run | Streamlit dashboard |
| `05_retry_history.png` | Retry analysis: 168 API calls, 12 orders retried, 9 recovered, 3 reached the limit | Streamlit dashboard |
| `06_reports.png` | Reports page with CSV and JSON downloads | Streamlit dashboard |
| `07_run_workflow.png` | The Run workflow page after processing `orders.csv` into an empty database | Streamlit dashboard |
| `08_cli_workflow_run.png` | Command-line run: retry warnings, final failures and the stage summary | Real output from `reports/sample_run/console.txt` (WARNING and ERROR lines and the summary; INFO lines not shown), rendered in a terminal-style page |
| `09_test_execution.png` | Unit, integration and end-to-end suites: 176 + 63 + 27 tests passed | Real pytest console output, rendered in a terminal-style page |
| `10_integrity_checks.png` | `check-db` after the sample run: 13/13 checks pass | Real console output (`reports/sample_run/integrity_checks.txt`), rendered in a terminal-style page |
| `11_pytest_html_report.png` | pytest-html report: 266 passed, 0 failed | `reports/tests/test_report.html` opened in Chromium |

The dashboard captures were taken in a Linux workspace. The tests also run on Windows in GitHub Actions; see the Actions tab of the repository.
