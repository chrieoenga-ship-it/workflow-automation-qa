"""Shared fixtures. Tests never touch the real database, reports or logs folders."""

from __future__ import annotations

import csv
import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mock_api.server import MockApiServer  # noqa: E402
from src.config import RetryPolicy, load_settings  # noqa: E402
from src.database import Database  # noqa: E402
from src.ingestion import ORDER_FIELDS  # noqa: E402

AS_OF = date(2026, 11, 29)
FAST_TIMEOUT = 0.3  # client timeout used in tests
SLOW_RESPONSE = 0.6  # mock "timeout" steps answer after this long (> FAST_TIMEOUT)


@pytest.fixture
def settings(tmp_path):
    s = load_settings(env={})
    return s.with_overrides(
        db_path=tmp_path / "test.db",
        reports_dir=tmp_path / "reports",
        log_dir=tmp_path / "logs",
        api_timeout=FAST_TIMEOUT,
        mock_slow_response=SLOW_RESPONSE,
        scenarios_file=None,
        retry=RetryPolicy(max_attempts=3, backoff_base=0.01, backoff_factor=2.0, backoff_max=0.05),
        as_of=AS_OF,
    )


@pytest.fixture
def rules(settings):
    return settings.rules


@pytest.fixture
def db(settings):
    database = Database(settings.db_path)
    yield database
    database.close()


@pytest.fixture
def mock_api():
    """Factory: mock_api(scenarios) -> running MockApiServer, stopped after the test."""
    servers = []

    def start(scenarios=None, slow_response=SLOW_RESPONSE, state_file=None):
        server = MockApiServer(scenarios or {}, slow_response=slow_response, state_file=state_file).start()
        servers.append(server)
        return server

    yield start
    for s in servers:
        s.stop()


@pytest.fixture
def no_sleep():
    """Records requested sleeps instead of sleeping."""
    calls: list[float] = []

    def sleep(seconds: float) -> None:
        calls.append(seconds)

    sleep.calls = calls
    return sleep


def make_order(n: int = 1, **changes) -> dict:
    order = {
        "order_id": f"ORD-{n:06d}",
        "customer_name": "Test Customer",
        "customer_email": f"customer{n}@example.com",
        "product_sku": "KBD-1001",
        "quantity": "2",
        "unit_price": "99.90",
        "currency": "EUR",
        "order_date": "2026-10-15",
        "country": "FR",
    }
    order.update(changes)
    return order


@pytest.fixture
def order_factory():
    return make_order


def write_csv(path: Path, rows: list[dict], fields=ORDER_FIELDS) -> Path:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fields), extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def write_json(path: Path, payload) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@pytest.fixture
def csv_file(tmp_path):
    def make(rows, name="orders.csv", fields=ORDER_FIELDS):
        return write_csv(tmp_path / name, rows, fields)
    return make


@pytest.fixture
def json_file(tmp_path):
    def make(payload, name="orders.json"):
        return write_json(tmp_path / name, payload)
    return make
