"""Integration tests: the workflow engine with the real database and the real mock API."""

from __future__ import annotations

import json

import pytest

from src.api_client import OrderApiClient
from src.config import RetryPolicy
from src.workflow import WorkflowError, WorkflowRunner
from tests.conftest import FAST_TIMEOUT, make_order


def runner(settings, db, server, no_sleep, **kw):
    return WorkflowRunner(settings, db, OrderApiClient(server.url, FAST_TIMEOUT), sleep=no_sleep, **kw)


def mixed_rows():
    return [
        make_order(1),                                   # ok
        make_order(2),                                   # 503, 503, ok
        make_order(3),                                   # 422 permanent
        make_order(4),                                   # 503 always -> exhausted
        make_order(5, quantity="0"),                     # rejected: rule
        make_order(6, customer_email="not-an-email"),    # rejected: schema
        make_order(1),                                   # rejected: duplicate id
        make_order(7),                                   # 429, ok
    ]


SCENARIOS = {"ORD-000002": ["503", "503", "ok"], "ORD-000003": ["422"], "ORD-000004": ["503"],
             "ORD-000007": ["429", "ok"]}


@pytest.fixture
def mixed_run(settings, db, mock_api, csv_file, no_sleep):
    server = mock_api(SCENARIOS)
    result = runner(settings, db, server, no_sleep).run(csv_file(mixed_rows()))
    return result, db, server, no_sleep


def test_counts_for_mixed_input(mixed_run):
    result, *_ = mixed_run
    assert result.status == "completed"
    assert result.totals == {"records_read": 8, "succeeded": 3, "failed": 2, "rejected": 3,
                             "skipped_already_processed": 0, "retries": 5, "orders_retried": 3}


def test_stage_results(mixed_run):
    result, *_ = mixed_run
    stages = {s.stage: (s.records_in, s.records_out, s.rejected) for s in result.stages}
    assert stages["schema_validation"] == (8, 7, 1)
    assert stages["business_rules"] == (7, 6, 1)
    assert stages["duplicate_detection"] == (6, 5, 1)
    assert stages["api_processing"] == (5, 3, 2)


def test_orders_are_persisted_with_outcomes(mixed_run):
    _, db, *_ = mixed_run
    rows = {r["order_id"]: r for r in db.query("SELECT * FROM orders")}
    assert set(rows) == {"ORD-000001", "ORD-000002", "ORD-000003", "ORD-000004", "ORD-000007"}
    assert rows["ORD-000002"]["status"] == "succeeded" and rows["ORD-000002"]["attempts"] == 3
    assert rows["ORD-000003"]["error_code"] == "E_API_REJECTED" and rows["ORD-000003"]["attempts"] == 1
    assert rows["ORD-000004"]["error_code"] == "E_RETRY_EXHAUSTED" and rows["ORD-000004"]["attempts"] == 3
    assert all(r["confirmation_id"] for r in rows.values() if r["status"] == "succeeded")


def test_retry_history_and_backoff_are_recorded(mixed_run):
    _, db, _, no_sleep = mixed_run
    hist = db.query("SELECT order_id, attempt, outcome, http_status FROM retry_history WHERE order_id = 'ORD-000002'"
                    " ORDER BY attempt")
    assert [(h["attempt"], h["outcome"], h["http_status"]) for h in hist] == \
        [(1, "retryable_error", 503), (2, "retryable_error", 503), (3, "success", None)]
    assert no_sleep.calls == [0.01, 0.02, 0.01, 0.02, 0.01]  # ORD-2: 2 waits, ORD-4: 2 waits, ORD-7: 1 wait


def test_permanent_api_error_not_retried(mixed_run):
    _, db, server, _ = mixed_run
    assert server.state.attempts["ORD-000003"] == 1
    assert server.state.attempts["ORD-000004"] == 3


def test_errors_are_categorised(mixed_run):
    _, db, *_ = mixed_run
    cats = {(r["category"], r["error_code"]): r["n"] for r in db.query(
        "SELECT category, error_code, COUNT(*) n FROM errors GROUP BY category, error_code")}
    assert cats == {("BUSINESS_RULE", "E_INVALID_QUANTITY"): 1, ("SCHEMA", "E_INVALID_EMAIL"): 1,
                    ("DUPLICATE", "E_DUPLICATE_ORDER_ID"): 1, ("API_TRANSIENT", "E_API_HTTP_5XX"): 5,
                    ("API_PERMANENT", "E_API_REJECTED"): 1, ("API_TRANSIENT", "E_API_RATE_LIMITED"): 1,
                    ("RETRY_EXHAUSTED", "E_RETRY_EXHAUSTED"): 1}


def test_rejected_records_keep_raw_data(mixed_run):
    _, db, *_ = mixed_run
    rej = db.query("SELECT row_number, error_codes, raw_record FROM rejected_records ORDER BY row_number")
    assert [(r["row_number"], r["error_codes"]) for r in rej] == \
        [(5, "E_INVALID_QUANTITY"), (6, "E_INVALID_EMAIL"), (7, "E_DUPLICATE_ORDER_ID")]
    assert json.loads(rej[1]["raw_record"])["customer_email"] == "not-an-email"


def test_integrity_checks_pass_after_run(mixed_run):
    _, db, *_ = mixed_run
    assert all(rows == [] for rows in db.run_checks().values())


def test_reports_are_written(mixed_run, settings):
    result, *_ = mixed_run
    files = sorted(p.name for p in result.report_dir.iterdir())
    assert "summary.json" in files and "failed_orders.csv" in files and "retry_history.json" in files
    assert len(files) == 12


def test_rerun_skips_already_processed_orders(mixed_run, settings, csv_file):
    first, db, server, no_sleep = mixed_run
    created_before = server.state.stats()["created"]
    second = runner(settings, db, server, no_sleep).run(csv_file(mixed_rows(), name="again.csv"))
    assert second.totals["skipped_already_processed"] == 3
    assert second.totals["succeeded"] == 0
    assert server.state.stats()["created"] == created_before  # no duplicate transactions


def test_failed_orders_are_retried_on_a_later_run(settings, db, mock_api, csv_file, no_sleep):
    s1 = mock_api({"ORD-000001": ["503"]})
    path = csv_file([make_order(1)])
    first = runner(settings, db, s1, no_sleep).run(path)
    assert first.totals["failed"] == 1
    s2 = mock_api()  # the API has recovered
    second = runner(settings, db, s2, no_sleep).run(path)
    assert second.totals["succeeded"] == 1 and db.get_order("ORD-000001")["status"] == "succeeded"
    assert all(rows == [] for rows in db.run_checks().values())


def test_history_of_an_earlier_execution_is_preserved(settings, db, mock_api, csv_file, no_sleep, tmp_path):
    """Regression test for DEF-01: re-processing an order must not rewrite an older execution's results."""
    from src.reporting import export_reports
    s1 = mock_api({"ORD-000001": ["503"]})
    path = csv_file([make_order(1), make_order(2)])
    first = runner(settings, db, s1, no_sleep, write_reports=False).run(path)
    runner(settings, db, mock_api(), no_sleep, write_reports=False).run(path)
    export_reports(db, first.execution_id, tmp_path / "first")
    failed = json.loads((tmp_path / "first" / "failed_orders.json").read_text(encoding="utf-8"))
    assert [f["order_id"] for f in failed] == ["ORD-000001"] and failed[0]["error_code"] == "E_RETRY_EXHAUSTED"
    assert db.execution_order(first.execution_id, "ORD-000001")["status"] == "failed"


def test_empty_input_completes_with_zero_records(settings, db, mock_api, tmp_path, no_sleep):
    p = tmp_path / "empty.csv"
    p.write_text("", encoding="utf-8")
    result = runner(settings, db, mock_api(), no_sleep).run(p)
    assert result.status == "completed" and result.totals["records_read"] == 0


@pytest.mark.parametrize("content,name,code", [
    ('[{"order_id": "ORD-000001",}', "bad.json", "E_MALFORMED_JSON"),
    ("order_id,quantity\nORD-000001,1\n", "cols.csv", "E_MISSING_COLUMNS"),
    ("x", "orders.xml", "E_UNSUPPORTED_FORMAT"),
])
def test_unusable_input_fails_the_execution(settings, db, mock_api, tmp_path, no_sleep, content, name, code):
    p = tmp_path / name
    p.write_text(content, encoding="utf-8")
    result = runner(settings, db, mock_api(), no_sleep).run(p)
    assert result.status == "failed" and result.summary["error"]["code"] == code
    assert db.query("SELECT error_code FROM errors")[0]["error_code"] == code


def test_json_input_with_unexpected_types(settings, db, mock_api, json_file, no_sleep):
    payload = {"orders": [dict(make_order(1), quantity=2, unit_price=10.5),
                          dict(make_order(2), quantity=[2]), dict(make_order(3), unit_price=True), "junk"]}
    result = runner(settings, db, mock_api(), no_sleep).run(json_file(payload))
    assert (result.totals["succeeded"], result.totals["rejected"]) == (1, 3)


def test_max_attempts_one_disables_retries(settings, db, mock_api, csv_file, no_sleep):
    s = settings.with_overrides(retry=RetryPolicy(max_attempts=1))
    server = mock_api({"ORD-000001": ["503", "ok"]})
    result = runner(s, db, server, no_sleep).run(csv_file([make_order(1)]))
    assert result.totals["failed"] == 1 and server.state.attempts["ORD-000001"] == 1


# ------------------------------------------------------------------ recovery
def test_interrupted_run_resumes_without_duplicate_orders(settings, db, mock_api, csv_file, no_sleep):
    server = mock_api({"ORD-000003": ["503", "ok"]})
    path = csv_file([make_order(n) for n in range(1, 7)])
    r = runner(settings, db, server, no_sleep)
    first = r.run(path, interrupt_after=3)
    assert first.status == "interrupted"
    assert first.totals["succeeded"] == 2  # third order accepted by the API but not saved
    assert db.get_order("ORD-000003")["status"] == "processing"

    resumed = r.resume(first.execution_id)
    assert resumed.status == "completed" and resumed.totals["succeeded"] == 6
    order3 = db.get_order("ORD-000003")
    assert order3["api_duplicate"] == 1  # idempotent replay, same confirmation
    assert order3["attempts"] == 3  # 503 + ok before the crash, reconciliation call after
    assert server.state.stats()["created"] == 6  # every order created exactly once
    assert db.get_execution(first.execution_id)["resumed_count"] == 1
    assert all(rows == [] for rows in db.run_checks().values())


def test_resume_refuses_changed_input(settings, db, mock_api, csv_file, no_sleep):
    r = runner(settings, db, mock_api(), no_sleep)
    path = csv_file([make_order(n) for n in range(1, 4)])
    first = r.run(path, interrupt_after=1)
    csv_file([make_order(9)])  # overwrite the same file
    with pytest.raises(WorkflowError) as exc:
        r.resume(first.execution_id)
    assert exc.value.code == "E_INPUT_CHANGED"
    assert db.get_execution(first.execution_id)["status"] == "interrupted"


def test_resume_refuses_completed_or_unknown_execution(settings, db, mock_api, csv_file, no_sleep):
    r = runner(settings, db, mock_api(), no_sleep)
    done = r.run(csv_file([make_order(1)]))
    for eid in (done.execution_id, "EXE-DOES-NOT-EXIST"):
        with pytest.raises(WorkflowError) as exc:
            r.resume(eid)
        assert exc.value.code == "E_NOT_RESUMABLE"


def test_resume_does_not_duplicate_rejections(settings, db, mock_api, csv_file, no_sleep):
    r = runner(settings, db, mock_api(), no_sleep)
    path = csv_file([make_order(1, quantity="0"), make_order(2), make_order(3)])
    first = r.run(path, interrupt_after=1)
    r.resume(first.execution_id)
    assert db.scalar("SELECT COUNT(*) FROM rejected_records") == 1
    assert db.scalar("SELECT COUNT(*) FROM errors WHERE category = 'BUSINESS_RULE'") == 1


def test_embedded_mode_starts_and_stops_the_mock(settings, db, csv_file, no_sleep):
    s = settings.with_overrides(api_url="embedded")
    result = WorkflowRunner(s, db, sleep=no_sleep).run(csv_file([make_order(1), make_order(2)]))
    assert result.totals["succeeded"] == 2
    assert db.get_execution(result.execution_id)["api_url"] == "embedded"


def test_unreachable_api_fails_orders_after_retries(settings, db, csv_file, no_sleep):
    client = OrderApiClient("http://127.0.0.1:9", timeout=FAST_TIMEOUT)  # nothing listens on port 9
    result = WorkflowRunner(settings, db, client, sleep=no_sleep).run(csv_file([make_order(1)]))
    order = db.get_order("ORD-000001")
    assert result.totals["failed"] == 1 and order["error_code"] == "E_RETRY_EXHAUSTED" and order["attempts"] == 3
