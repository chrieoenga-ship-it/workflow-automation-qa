"""SQLite persistence layer. All SQL lives here or in sql/*.sql."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import ROOT

SCHEMA_FILE = ROOT / "sql" / "schema.sql"
CHECKS_FILE = ROOT / "sql" / "validation_queries.sql"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 10000")
        self.init_schema()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    @contextmanager
    def transaction(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = self.conn.execute(sql, tuple(params)).fetchone()
        return row[0] if row else None

    # --- executions -------------------------------------------------------
    def create_execution(self, execution_id: str, input_file: str, api_url: str, max_attempts: int) -> None:
        with self.transaction() as c:
            c.execute(
                "INSERT INTO workflow_executions (execution_id, started_at, status, input_file, api_url, max_attempts)"
                " VALUES (?, ?, 'running', ?, ?, ?)",
                (execution_id, utc_now(), input_file, api_url, max_attempts),
            )

    def update_execution(self, execution_id: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.transaction() as c:
            c.execute(f"UPDATE workflow_executions SET {cols} WHERE execution_id = ?", (*fields.values(), execution_id))

    def get_execution(self, execution_id: str) -> dict | None:
        rows = self.query("SELECT * FROM workflow_executions WHERE execution_id = ?", (execution_id,))
        return rows[0] if rows else None

    def latest_execution(self) -> dict | None:
        rows = self.query("SELECT * FROM workflow_executions ORDER BY started_at DESC, rowid DESC LIMIT 1")
        return rows[0] if rows else None

    def list_executions(self) -> list[dict]:
        return self.query("SELECT * FROM workflow_executions ORDER BY started_at DESC, rowid DESC")

    # --- events and errors ------------------------------------------------
    def add_event(self, execution_id: str, stage: str, event: str, detail: str | None = None,
                  order_id: str | None = None, row_number: int | None = None) -> None:
        with self.transaction() as c:
            c.execute(
                "INSERT INTO processing_events (execution_id, order_id, row_number, stage, event, detail, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (execution_id, order_id, row_number, stage, event, detail, utc_now()),
            )

    def add_error(self, execution_id: str, stage: str, category: str, code: str, message: str,
                  order_id: str | None = None, row_number: int | None = None, field: str | None = None,
                  retryable: bool = False, http_status: int | None = None) -> None:
        with self.transaction() as c:
            c.execute(
                "INSERT INTO errors (execution_id, order_id, row_number, stage, category, error_code, field, message,"
                " retryable, http_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (execution_id, order_id, row_number, stage, category, code, field, message,
                 int(retryable), http_status, utc_now()),
            )

    # --- rejected records -------------------------------------------------
    def rejected_exists(self, execution_id: str, row_number: int) -> bool:
        return bool(self.scalar("SELECT 1 FROM rejected_records WHERE execution_id = ? AND row_number = ?",
                                (execution_id, row_number)))

    def add_rejected(self, execution_id: str, row_number: int, order_id: str | None, codes: list[str],
                     messages: list[str], raw: dict) -> None:
        with self.transaction() as c:
            c.execute(
                "INSERT INTO rejected_records (execution_id, row_number, order_id, error_codes, messages, raw_record,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (execution_id, row_number, order_id, ";".join(codes), " | ".join(messages),
                 json.dumps(raw, default=str, ensure_ascii=False), utc_now()),
            )

    # --- orders -----------------------------------------------------------
    def get_order(self, order_id: str) -> dict | None:
        rows = self.query("SELECT * FROM orders WHERE order_id = ?", (order_id,))
        return rows[0] if rows else None

    def start_order(self, execution_id: str, row_number: int, payload: dict) -> None:
        """Insert or reset an order to 'processing' before calling the API."""
        now = utc_now()
        with self.transaction() as c:
            c.execute(
                """INSERT INTO orders (order_id, execution_id, row_number, customer_name, customer_email, product_sku,
                       quantity, unit_price, currency, order_date, country, total, status, attempts, created_at, updated_at)
                   VALUES (:order_id, :execution_id, :row_number, :customer_name, :customer_email, :product_sku,
                       :quantity, :unit_price, :currency, :order_date, :country, :total, 'processing', 0, :now, :now)
                   ON CONFLICT(order_id) DO UPDATE SET execution_id = excluded.execution_id,
                       row_number = excluded.row_number, status = 'processing', error_code = NULL,
                       error_message = NULL, updated_at = excluded.updated_at""",
                {**payload, "execution_id": execution_id, "row_number": row_number, "now": now},
            )
            c.execute(
                """INSERT INTO execution_orders (execution_id, order_id, row_number, status, updated_at)
                   VALUES (?, ?, ?, 'processing', ?)
                   ON CONFLICT(execution_id, order_id) DO UPDATE SET status = 'processing', updated_at = excluded.updated_at""",
                (execution_id, payload["order_id"], row_number, now),
            )

    def finish_order(self, execution_id: str, order_id: str, status: str, attempts: int, confirmation_id: str | None = None,
                     api_duplicate: bool = False, error_code: str | None = None, error_message: str | None = None) -> None:
        values = (status, attempts, confirmation_id, int(api_duplicate), error_code, error_message, utc_now())
        with self.transaction() as c:  # both tables in one transaction
            c.execute(
                "UPDATE orders SET status = ?, attempts = ?, confirmation_id = ?, api_duplicate = ?, error_code = ?,"
                " error_message = ?, updated_at = ? WHERE order_id = ?",
                (*values, order_id),
            )
            c.execute(
                "UPDATE execution_orders SET status = ?, attempts = ?, confirmation_id = ?, api_duplicate = ?, error_code = ?,"
                " error_message = ?, updated_at = ? WHERE execution_id = ? AND order_id = ?",
                (*values, execution_id, order_id),
            )

    def execution_order(self, execution_id: str, order_id: str) -> dict | None:
        rows = self.query("SELECT * FROM execution_orders WHERE execution_id = ? AND order_id = ?", (execution_id, order_id))
        return rows[0] if rows else None

    # --- retry history ----------------------------------------------------
    def add_attempt(self, execution_id: str, order_id: str, attempt: int, outcome: str, error_code: str | None,
                    http_status: int | None, message: str | None, delay: float, duration: float) -> None:
        with self.transaction() as c:
            c.execute(
                "INSERT INTO retry_history (execution_id, order_id, attempt, outcome, error_code, http_status, message,"
                " delay_before_next, duration_s, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (execution_id, order_id, attempt, outcome, error_code, http_status, message, delay, duration, utc_now()),
            )

    def attempts_logged(self, execution_id: str, order_id: str) -> int:
        return int(self.scalar("SELECT COUNT(*) FROM retry_history WHERE execution_id = ? AND order_id = ?",
                               (execution_id, order_id)) or 0)

    # --- integrity checks ---------------------------------------------------
    def run_checks(self) -> dict[str, list[dict]]:
        """Run sql/validation_queries.sql; returns {check_name: violating rows}."""
        text = CHECKS_FILE.read_text(encoding="utf-8")
        results: dict[str, list[dict]] = {}
        for block in re.split(r"^-- name: ", text, flags=re.M)[1:]:
            name, _, body = block.partition("\n")
            sql = "\n".join(line for line in body.splitlines() if not line.strip().startswith("--")).strip()
            results[name.strip()] = self.query(sql.rstrip(";"))
        return results
