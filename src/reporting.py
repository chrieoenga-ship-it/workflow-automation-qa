"""Stage 8: report generation (CSV and JSON) from what is stored in SQLite."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .database import Database

REPORTS = {
    "successful_orders": (
        "SELECT e.order_id, e.row_number, o.customer_email, o.product_sku, o.quantity, o.unit_price, o.currency, o.total,"
        " e.confirmation_id, e.attempts, e.api_duplicate, e.updated_at FROM execution_orders e"
        " JOIN orders o ON o.order_id = e.order_id WHERE e.execution_id = ? AND e.status = 'succeeded' ORDER BY e.row_number"
    ),
    "failed_orders": (
        "SELECT e.order_id, e.row_number, o.customer_email, o.product_sku, o.quantity, o.unit_price, o.currency, o.total,"
        " e.attempts, e.error_code, e.error_message, e.updated_at FROM execution_orders e"
        " JOIN orders o ON o.order_id = e.order_id WHERE e.execution_id = ? AND e.status = 'failed' ORDER BY e.row_number"
    ),
    "rejected_records": (
        "SELECT row_number, order_id, error_codes, messages, raw_record FROM rejected_records"
        " WHERE execution_id = ? ORDER BY row_number"
    ),
    "retry_history": (
        "SELECT order_id, attempt, outcome, error_code, http_status, message, delay_before_next, duration_s,"
        " created_at FROM retry_history WHERE execution_id = ? ORDER BY id"
    ),
    "errors": (
        "SELECT id, order_id, row_number, stage, category, error_code, field, message, retryable, http_status,"
        " created_at FROM errors WHERE execution_id = ? ORDER BY id"
    ),
}


def build_summary(db: Database, execution_id: str) -> dict:
    ex = db.get_execution(execution_id)
    if ex is None:
        raise KeyError(f"Unknown execution {execution_id}")
    processed = ex["succeeded"] + ex["failed"]
    by_code = db.query(
        "SELECT category, error_code, COUNT(*) AS count FROM errors WHERE execution_id = ?"
        " GROUP BY category, error_code ORDER BY count DESC, error_code",
        (execution_id,),
    )
    by_category = db.query(
        "SELECT category, COUNT(*) AS count FROM errors WHERE execution_id = ? GROUP BY category ORDER BY count DESC",
        (execution_id,),
    )
    retried_orders = db.scalar(
        "SELECT COUNT(DISTINCT order_id) FROM retry_history WHERE execution_id = ? AND attempt > 1", (execution_id,)
    )
    return {
        "execution_id": ex["execution_id"],
        "status": ex["status"],
        "input_file": ex["input_file"],
        "input_sha256": ex["input_sha256"],
        "started_at": ex["started_at"],
        "finished_at": ex["finished_at"],
        "duration_seconds": ex["duration_s"],
        "max_attempts": ex["max_attempts"],
        "resumed_count": ex["resumed_count"],
        "totals": {
            "records_read": ex["total_records"],
            "succeeded": ex["succeeded"],
            "failed": ex["failed"],
            "rejected": ex["rejected"],
            "skipped_already_processed": ex["skipped"],
            "retries": ex["retries"],
            "orders_retried": retried_orders or 0,
        },
        "success_rate_of_sent_orders": round(ex["succeeded"] / processed * 100, 2) if processed else None,
        "acceptance_rate_of_records": round(ex["succeeded"] / ex["total_records"] * 100, 2) if ex["total_records"] else None,
        "errors_by_category": by_category,
        "errors_by_code": by_code,
        "error": {"code": ex["error_code"], "message": ex["error_message"]} if ex["error_code"] else None,
    }


def summary_markdown(s: dict) -> str:
    t = s["totals"]
    lines = [
        f"# Workflow execution summary: {s['execution_id']}",
        "",
        f"- Status: **{s['status']}**",
        f"- Input: `{s['input_file']}`",
        f"- Started: {s['started_at']} | Finished: {s['finished_at']} | Duration: {s['duration_seconds']} s",
        f"- Max attempts per order: {s['max_attempts']} | Resumed: {s['resumed_count']} time(s)",
        "",
        "| Records read | Succeeded | Failed | Rejected | Skipped (already processed) | Retries |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {t['records_read']} | {t['succeeded']} | {t['failed']} | {t['rejected']} | "
        f"{t['skipped_already_processed']} | {t['retries']} |",
        "",
        f"Success rate of orders sent to the API: {s['success_rate_of_sent_orders']}%",
        "",
        "## Errors by code",
        "",
        "| Category | Code | Count |",
        "|---|---|---:|",
    ]
    lines += [f"| {e['category']} | {e['error_code']} | {e['count']} |" for e in s["errors_by_code"]] or ["| - | - | 0 |"]
    if s.get("error"):
        lines += ["", f"Run error: {s['error']['code']}: {s['error']['message']}"]
    return "\n".join(lines) + "\n"


def report_frames(db: Database, execution_id: str) -> dict[str, pd.DataFrame]:
    return {name: pd.read_sql_query(sql, db.conn, params=(execution_id,)) for name, sql in REPORTS.items()}


def export_reports(db: Database, execution_id: str, out_dir: Path, formats: tuple[str, ...] = ("csv", "json")) -> list[Path]:
    """Write all reports for one execution. Returns the files written."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    summary = build_summary(db, execution_id)
    p = out_dir / "summary.json"
    p.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    written.append(p)
    p = out_dir / "summary.md"
    p.write_text(summary_markdown(summary), encoding="utf-8")
    written.append(p)
    for name, df in report_frames(db, execution_id).items():
        if "csv" in formats:
            p = out_dir / f"{name}.csv"
            df.to_csv(p, index=False, lineterminator="\n")
            written.append(p)
        if "json" in formats:
            p = out_dir / f"{name}.json"
            p.write_text(df.to_json(orient="records", indent=2), encoding="utf-8")
            written.append(p)
    return written
