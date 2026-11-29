"""Integration tests: report generation from stored results."""

from __future__ import annotations

import json

import pandas as pd

from src.api_client import OrderApiClient
from src.reporting import build_summary, export_reports, summary_markdown
from src.workflow import WorkflowRunner
from tests.conftest import FAST_TIMEOUT, make_order


def run_small(settings, db, mock_api, csv_file, no_sleep):
    server = mock_api({"ORD-000002": ["500", "ok"], "ORD-000003": ["422"]})
    rows = [make_order(1), make_order(2), make_order(3), make_order(4, unit_price="abc")]
    r = WorkflowRunner(settings, db, OrderApiClient(server.url, FAST_TIMEOUT), sleep=no_sleep, write_reports=False)
    return r.run(csv_file(rows))


def test_export_writes_csv_and_json(settings, db, mock_api, csv_file, no_sleep, tmp_path):
    result = run_small(settings, db, mock_api, csv_file, no_sleep)
    files = export_reports(db, result.execution_id, tmp_path / "out")
    names = sorted(f.name for f in files)
    assert names == sorted(["summary.json", "summary.md"] + [f"{n}.{ext}" for n in
                           ("successful_orders", "failed_orders", "rejected_records", "retry_history", "errors")
                           for ext in ("csv", "json")])


def test_report_contents_match_database(settings, db, mock_api, csv_file, no_sleep, tmp_path):
    result = run_small(settings, db, mock_api, csv_file, no_sleep)
    out = tmp_path / "out"
    export_reports(db, result.execution_id, out)
    ok = pd.read_csv(out / "successful_orders.csv")
    failed = json.loads((out / "failed_orders.json").read_text(encoding="utf-8"))
    rejected = pd.read_csv(out / "rejected_records.csv")
    retries = pd.read_csv(out / "retry_history.csv")
    assert list(ok["order_id"]) == ["ORD-000001", "ORD-000002"]
    assert ok.loc[ok.order_id == "ORD-000002", "attempts"].item() == 2
    assert [f["order_id"] for f in failed] == ["ORD-000003"] and failed[0]["error_code"] == "E_API_REJECTED"
    assert list(rejected["error_codes"]) == ["E_INVALID_TYPE"]
    assert len(retries) == 4  # ORD-1 x1, ORD-2 x2, ORD-3 x1


def test_csv_only_export(settings, db, mock_api, csv_file, no_sleep, tmp_path):
    result = run_small(settings, db, mock_api, csv_file, no_sleep)
    files = export_reports(db, result.execution_id, tmp_path / "csv", formats=("csv",))
    assert not [f for f in files if f.suffix == ".json" and f.name != "summary.json"]


def test_summary_figures(settings, db, mock_api, csv_file, no_sleep):
    result = run_small(settings, db, mock_api, csv_file, no_sleep)
    s = build_summary(db, result.execution_id)
    assert s["totals"]["succeeded"] == 2 and s["totals"]["failed"] == 1 and s["totals"]["rejected"] == 1
    assert s["success_rate_of_sent_orders"] == 66.67
    assert s["acceptance_rate_of_records"] == 50.0
    assert {e["error_code"] for e in s["errors_by_code"]} == {"E_API_HTTP_5XX", "E_API_REJECTED", "E_INVALID_TYPE"}
    md = summary_markdown(s)
    assert result.execution_id in md and "| 4 | 2 | 1 | 1 | 0 | 1 |" in md


def test_summary_of_unknown_execution_raises(db):
    import pytest
    with pytest.raises(KeyError):
        build_summary(db, "EXE-NOPE")
