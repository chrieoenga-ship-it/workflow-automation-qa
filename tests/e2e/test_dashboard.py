"""End-to-end tests: the Streamlit dashboard, run headless with streamlit.testing.

The dashboard reads a database produced by a real workflow run, and the tests
check that each page renders without errors and shows the stored figures.
"""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from src.api_client import OrderApiClient  # noqa: E402
from src.database import Database  # noqa: E402
from src.workflow import WorkflowRunner  # noqa: E402
from tests.conftest import FAST_TIMEOUT, ROOT, make_order  # noqa: E402

APP = str(ROOT / "dashboard" / "app.py")
PAGES = ["Overview", "Run workflow", "Execution history", "Orders", "Error log", "Retry history", "Reports"]


@pytest.fixture
def populated(settings, mock_api, csv_file, no_sleep, monkeypatch):
    server = mock_api({"ORD-000002": ["503", "ok"], "ORD-000003": ["422"]})
    rows = [make_order(1), make_order(2), make_order(3), make_order(4, quantity="0")]
    with Database(settings.db_path) as db:
        result = WorkflowRunner(settings, db, OrderApiClient(server.url, FAST_TIMEOUT), sleep=no_sleep,
                                write_reports=False).run(csv_file(rows))
    monkeypatch.setenv("WFQA_DB_PATH", str(settings.db_path))
    monkeypatch.setenv("WFQA_LOG_DIR", str(settings.log_dir))
    return result


def kpi_text(at: AppTest) -> str:
    return " ".join(m.value for m in at.markdown)


def test_dashboard_without_database_shows_guidance(tmp_path, monkeypatch):
    monkeypatch.setenv("WFQA_DB_PATH", str(tmp_path / "none.db"))
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "No executions are stored yet" in at.info[0].value


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders(populated, page):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.radio[0].set_value(page).run()
    assert not at.exception, at.exception
    assert at.title[0].value


def test_overview_shows_stored_figures(populated):
    at = AppTest.from_file(APP, default_timeout=30).run()
    text = kpi_text(at)
    assert populated.execution_id in text
    for label, value in (("Records read", 4), ("Succeeded", 2), ("Failed", 1), ("Rejected", 1), ("Retries", 1)):
        assert f"<small>{label}</small><b>{value}</b>" in text
    assert "<b>66.7%</b>" in text  # 2 of the 3 orders sent to the API


def test_orders_page_filters_by_status(populated):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Orders").run()
    assert len(at.dataframe[0].value) == 3  # orders sent to the API
    at.multiselect[0].set_value(["failed"]).run()
    df = at.dataframe[0].value
    assert list(df["order_id"]) == ["ORD-000003"] and list(df["error_code"]) == ["E_API_REJECTED"]
    assert len(at.dataframe[1].value) == 1  # rejected input row


def test_error_log_filters_by_category(populated):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Error log").run()
    assert len(at.dataframe[0].value) == 3
    at.multiselect[0].set_value(["API_TRANSIENT"]).run()
    df = at.dataframe[0].value
    assert list(df["error_code"]) == ["E_API_HTTP_5XX"] and list(df["http_status"]) == [503]


def test_run_workflow_page_processes_a_file(settings, monkeypatch, tmp_path):
    monkeypatch.setenv("WFQA_DB_PATH", str(tmp_path / "dash.db"))
    monkeypatch.setenv("WFQA_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("WFQA_API_TIMEOUT", "0.3")
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.sidebar.radio[0].set_value("Run workflow").run()
    at.selectbox[0].set_value("orders_sample.json (12 rows, JSON)").run()
    at.button[0].click().run()
    assert not at.exception
    text = kpi_text(at)
    assert "COMPLETED" in text and "<small>Succeeded</small><b>10</b>" in text
    with Database(tmp_path / "dash.db") as db:
        assert db.latest_execution()["succeeded"] == 10
