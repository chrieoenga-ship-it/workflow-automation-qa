"""Build docs/test_cases.md from the real pytest collection.

    python scripts/build_test_cases.py

Every test case listed in the document exists in the suite (the script fails if
a test named in the coverage matrix is missing), so the document cannot drift
from the code.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LEVEL = {"unit": "Unit", "integration": "Integration", "e2e": "End-to-end"}
AREA = {
    "test_validation.py": "Validation", "test_ingestion.py": "Ingestion", "test_retry.py": "Retry policy",
    "test_api_client.py": "API client", "test_config.py": "Configuration", "test_api_integration.py": "API integration",
    "test_database.py": "Database", "test_workflow.py": "Workflow engine", "test_reporting.py": "Reporting",
    "test_end_to_end.py": "CLI end-to-end", "test_dashboard.py": "Dashboard",
}

# Required test areas (from the project brief) -> tests that cover them.
COVERAGE = OrderedDict([
    ("Valid input records", ["test_valid_order_passes_schema_and_rules", "test_reads_csv_rows_in_order",
                             "test_full_run_matches_every_expected_outcome"]),
    ("Missing mandatory fields", ["test_missing_mandatory_field"]),
    ("Invalid formats", ["test_invalid_order_id_format", "test_invalid_email", "test_invalid_sku_format",
                         "test_invalid_date", "test_invalid_currency_or_country_format"]),
    ("Duplicate orders", ["test_duplicate_order_id_rejects_later_copy", "test_duplicate_content_under_new_id",
                          "test_same_customer_different_quantity_is_not_a_duplicate"]),
    ("Invalid quantities", ["test_invalid_quantity", "test_quantity_boundaries_are_valid"]),
    ("Invalid prices", ["test_invalid_price", "test_price_boundaries_are_valid", "test_order_total_limit"]),
    ("API success responses", ["test_created_response", "test_order_is_created_with_confirmation"]),
    ("API timeouts", ["test_timeout_is_retryable", "test_real_timeout",
                      "test_timeout_then_retry_returns_original_confirmation"]),
    ("HTTP 4xx responses", ["test_http_errors_are_classified", "test_scripted_http_errors",
                            "test_permanent_api_error_not_retried"]),
    ("HTTP 5xx responses", ["test_http_errors_are_classified", "test_scripted_http_errors",
                            "test_transient_errors_recover_within_retry_limit"]),
    ("Retry behaviour", ["test_transient_failure_then_success", "test_exponential_backoff_delays",
                         "test_retry_history_and_backoff_are_recorded"]),
    ("Maximum retry limits", ["test_maximum_attempts_is_respected", "test_retry_limit_stops_requests",
                              "test_max_attempts_one_disables_retries"]),
    ("Database persistence", ["test_order_lifecycle_is_persisted", "test_orders_are_persisted_with_outcomes",
                              "test_integrity_checks_pass_after_run"]),
    ("Duplicate transaction prevention", ["test_same_idempotency_key_returns_same_confirmation",
                                          "test_rerun_skips_already_processed_orders",
                                          "test_second_run_skips_processed_orders_and_only_retries_failures"]),
    ("Workflow recovery", ["test_interrupted_run_resumes_without_duplicate_orders",
                           "test_interrupt_and_resume_reach_the_same_result", "test_resume_refuses_changed_input"]),
    ("Report generation", ["test_export_writes_csv_and_json", "test_report_contents_match_database",
                           "test_reports_and_log_file_are_created"]),
    ("Empty input files", ["test_empty_inputs_give_no_records", "test_empty_input_completes_with_zero_records"]),
    ("Malformed CSV and JSON", ["test_unusable_files_raise", "test_ragged_csv_rows_are_flagged_per_row",
                                "test_json_elements_that_are_not_objects_are_flagged"]),
    ("Unexpected data types", ["test_unexpected_data_types", "test_json_input_with_unexpected_types"]),
    ("Edge cases", ["test_order_total_exactly_at_limit_is_valid", "test_today_is_not_in_the_future",
                    "test_unreachable_api_fails_orders_after_retries", "test_non_utf8_file"]),
])


def collect() -> list[str]:
    out = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [line.strip() for line in out.splitlines() if "::" in line]


def describe(name: str) -> str:
    text = name.removeprefix("test_").replace("_", " ")
    return text[0].upper() + text[1:]


def main() -> None:
    nodes = collect()
    funcs: OrderedDict[tuple[str, str], int] = OrderedDict()
    for node in nodes:
        path, func = node.split("::", 1)
        func = re.sub(r"\[.*\]$", "", func)
        funcs[(path, func)] = funcs.get((path, func), 0) + 1
    names = {f for _, f in funcs}
    missing = [t for tests in COVERAGE.values() for t in tests if t not in names]
    if missing:
        raise SystemExit(f"Coverage matrix names tests that do not exist: {missing}")

    ids = {}
    lines = [
        "# Test cases",
        "",
        "Generated by `python scripts/build_test_cases.py` from the pytest collection, so every case listed",
        "here exists in the suite. Parametrised tests count once as a test case; the **Runs** column is the",
        "number of pytest test items it expands to.",
        "",
        f"**{len(funcs)} test cases, {len(nodes)} pytest items.** Results of the latest run: "
        "[`reports/tests/test_execution_report.md`](../reports/tests/test_execution_report.md).",
        "",
    ]
    table = ["| ID | Level | Area | Test case (pytest function) | Runs | File |", "|---|---|---|---|---:|---|"]
    for i, ((path, func), runs) in enumerate(funcs.items(), start=1):
        tc = f"TC-{i:03d}"
        ids[func] = ids.get(func, tc)
        parts = Path(path).parts
        level = LEVEL.get(parts[1], parts[1])
        area = AREA.get(parts[-1], parts[-1])
        table.append(f"| {tc} | {level} | {area} | {describe(func)} (`{func}`) | {runs} | `{path}` |")

    lines += ["## Coverage of the required test areas", "", "| Required area | Test cases |", "|---|---|"]
    for area, tests in COVERAGE.items():
        lines.append(f"| {area} | " + ", ".join(f"{ids[t]} `{t}`" for t in tests) + " |")
    lines += ["", "## Error codes and where they are tested", "",
              "Validation codes are produced by `src/validation.py`, ingestion codes by `src/ingestion.py`, API codes",
              "by `src/api_client.py`, `E_RETRY_EXHAUSTED` by `src/retry.py`. The end-to-end test checks the exact code",
              "for each of the 45 rejected rows in the sample data (`data/expected/expected_outcomes.csv`).", ""]
    lines += ["## All test cases", ""] + table + [""]
    (ROOT / "docs" / "test_cases.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"docs/test_cases.md: {len(funcs)} test cases, {len(nodes)} items")


if __name__ == "__main__":
    main()
