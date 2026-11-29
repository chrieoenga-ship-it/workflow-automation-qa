"""Integration tests: SQLite schema, constraints and the SQL integrity checks."""

from __future__ import annotations

import sqlite3

import pytest

from src.database import Database

TABLES = {"workflow_executions", "orders", "execution_orders", "rejected_records", "processing_events", "errors",
          "retry_history"}

PAYLOAD = {"order_id": "ORD-000001", "customer_name": "Ada Test", "customer_email": "ada@example.com",
           "product_sku": "KBD-1001", "quantity": 2, "unit_price": "10.00", "currency": "EUR",
           "order_date": "2026-10-01", "country": "FR", "total": "20.00"}


def test_schema_creates_all_tables(db):
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert names >= TABLES


def test_schema_is_safe_to_apply_twice(settings):
    with Database(settings.db_path) as a:
        a.create_execution("EXE-1", "in.csv", "embedded", 3)
    with Database(settings.db_path) as b:  # re-applies schema
        assert b.get_execution("EXE-1")["status"] == "running"


def test_order_lifecycle_is_persisted(db):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    db.start_order("EXE-1", 4, PAYLOAD)
    assert db.get_order("ORD-000001")["status"] == "processing"
    db.add_attempt("EXE-1", "ORD-000001", 1, "success", None, None, None, 0, 0.01)
    db.finish_order("EXE-1", "ORD-000001", "succeeded", 1, confirmation_id="CNF-1")
    row = db.get_order("ORD-000001")
    assert (row["status"], row["confirmation_id"], row["attempts"], row["row_number"]) == ("succeeded", "CNF-1", 1, 4)
    assert db.attempts_logged("EXE-1", "ORD-000001") == 1
    assert db.execution_order("EXE-1", "ORD-000001")["status"] == "succeeded"


def test_restarting_an_order_resets_error(db):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    db.start_order("EXE-1", 1, PAYLOAD)
    db.finish_order("EXE-1", "ORD-000001", "failed", 3, error_code="E_RETRY_EXHAUSTED", error_message="x")
    db.create_execution("EXE-2", "in.csv", "embedded", 3)
    db.start_order("EXE-2", 1, PAYLOAD)
    row = db.get_order("ORD-000001")
    assert row["execution_id"] == "EXE-2" and row["status"] == "processing" and row["error_code"] is None
    # the first execution keeps its own outcome (regression test for DEF-01)
    assert db.execution_order("EXE-1", "ORD-000001")["status"] == "failed"


def test_order_id_is_unique(db):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            "INSERT INTO orders (order_id, execution_id, row_number, customer_name, customer_email, product_sku,"
            " quantity, unit_price, currency, order_date, country, total, status, created_at, updated_at)"
            " VALUES ('ORD-1','EXE-1',1,'a','b','c',1,'1','EUR','d','FR','1','succeeded','t','t'),"
            " ('ORD-1','EXE-1',2,'a','b','c',1,'1','EUR','d','FR','1','succeeded','t','t')")


@pytest.mark.parametrize("column,value", [("quantity", 0), ("status", "lost")])
def test_check_constraints(db, column, value):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    payload = dict(PAYLOAD)
    db.start_order("EXE-1", 1, payload)
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(f"UPDATE orders SET {column} = ? WHERE order_id = 'ORD-000001'", (value,))


def test_foreign_keys_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.add_event("EXE-UNKNOWN", "workflow", "X")


def test_rejected_record_is_unique_per_row(db):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    db.add_rejected("EXE-1", 3, "ORD-000003", ["E_INVALID_EMAIL"], ["bad"], {"order_id": "ORD-000003"})
    assert db.rejected_exists("EXE-1", 3)
    with pytest.raises(sqlite3.IntegrityError):
        db.add_rejected("EXE-1", 3, "ORD-000003", ["E_INVALID_EMAIL"], ["bad"], {})


def test_integrity_checks_pass_on_empty_database(db):
    results = db.run_checks()
    assert len(results) == 13 and all(rows == [] for rows in results.values())


def test_integrity_checks_detect_violations(db):
    db.create_execution("EXE-1", "in.csv", "embedded", 3)
    db.start_order("EXE-1", 1, PAYLOAD)
    db.finish_order("EXE-1", "ORD-000001", "succeeded", 0, confirmation_id=None)
    db.add_attempt("EXE-1", "ORD-000002", 1, "permanent_error", "E_API_REJECTED", 422, "x", 0, 0)
    db.add_attempt("EXE-1", "ORD-000002", 2, "success", None, None, None, 0, 0)
    for n in range(1, 6):
        db.add_attempt("EXE-1", "ORD-000003", n, "retryable_error", "E_API_HTTP_5XX", 503, "x", 0, 0)
    results = db.run_checks()
    assert results["SUCCEEDED_WITHOUT_CONFIRMATION"] == [{"order_id": "ORD-000001"}]
    assert results["RETRIED_PERMANENT_ERRORS"]
    assert results["ATTEMPTS_ABOVE_LIMIT"][0]["order_id"] == "ORD-000003"
