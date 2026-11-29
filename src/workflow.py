"""Workflow engine: runs the eight stages and records everything in SQLite.

    1 ingestion -> 2 schema validation -> 3 business rules -> 4 duplicate detection
    -> 5 API processing -> 6 retry and recovery -> 7 persistence -> 8 reports

Recovery: an order is written as 'processing' before the API call and set to
'succeeded' or 'failed' after it. If a run stops in between, `resume` re-reads
the same input (checked by SHA-256), skips orders already finished in that
execution and re-sends the unfinished ones with the same Idempotency-Key, so
the API returns the original confirmation instead of creating a second order.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

from .api_client import ApiResult, OrderApiClient
from .config import Settings
from .database import Database, utc_now
from .ingestion import IngestionError, ingest
from .logging_config import get_logger
from .reporting import build_summary, export_reports
from .retry import E_RETRY_EXHAUSTED, AttemptRecord, call_with_retry
from .validation import ValidatedRecord, validate_all

E_INPUT_CHANGED = "E_INPUT_CHANGED"
E_NOT_RESUMABLE = "E_NOT_RESUMABLE"
E_UNEXPECTED = "E_UNEXPECTED"

log = get_logger()


class WorkflowError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class WorkflowInterrupted(Exception):
    """Raised by the --simulate-interrupt-after test hook to imitate a crash."""


@dataclass
class StageResult:
    stage: str
    records_in: int
    records_out: int
    rejected: int = 0
    note: str = ""


@dataclass
class RunResult:
    execution_id: str
    status: str
    summary: dict
    stages: list[StageResult] = field(default_factory=list)
    report_dir: Path | None = None

    @property
    def totals(self) -> dict:
        return self.summary["totals"]


def new_execution_id() -> str:
    return "EXE-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(2).upper()


class WorkflowRunner:
    def __init__(self, settings: Settings, db: Database, client: OrderApiClient | None = None,
                 sleep: Callable[[float], None] = time.sleep, write_reports: bool = True):
        self.settings = settings
        self.db = db
        self.client = client
        self.sleep = sleep
        self.write_reports = write_reports

    # ----------------------------------------------------------------- public
    def run(self, input_path: str | Path, interrupt_after: int | None = None,
            execution_id: str | None = None) -> RunResult:
        execution_id = execution_id or new_execution_id()
        self.db.create_execution(execution_id, str(input_path), self._api_label(), self.settings.retry.max_attempts)
        log.info("Execution %s started for %s", execution_id, input_path, extra={"execution_id": execution_id})
        return self._with_client(lambda c: self._execute(execution_id, Path(input_path), c, False, interrupt_after))

    def resume(self, execution_id: str, interrupt_after: int | None = None) -> RunResult:
        ex = self.db.get_execution(execution_id)
        if ex is None:
            raise WorkflowError(E_NOT_RESUMABLE, f"Execution {execution_id} does not exist")
        if ex["status"] not in ("interrupted", "running"):
            raise WorkflowError(E_NOT_RESUMABLE, f"Execution {execution_id} is '{ex['status']}', only interrupted runs can be resumed")
        self.db.update_execution(execution_id, status="running", resumed_count=ex["resumed_count"] + 1)
        log.info("Resuming execution %s", execution_id, extra={"execution_id": execution_id})
        return self._with_client(
            lambda c: self._execute(execution_id, Path(ex["input_file"]), c, True, interrupt_after, ex)
        )

    # ---------------------------------------------------------------- helpers
    def _api_label(self) -> str:
        if self.client is not None:
            return self.client.base_url
        return self.settings.api_url

    def _with_client(self, fn):
        if self.client is not None:
            return fn(self.client)
        if self.settings.api_url != "embedded":
            return fn(OrderApiClient(self.settings.api_url, self.settings.api_timeout,
                                     retryable_status=self.settings.retry.retry_on_status))
        from mock_api.server import MockApiServer, load_scenarios  # local import: only needed in embedded mode

        scenarios = load_scenarios(self.settings.scenarios_file)
        # the mock keeps accepted orders next to the database, so a resumed run meets the same "remote" state
        state_file = None if str(self.settings.db_path) == ":memory:" else \
            self.settings.db_path.with_name(self.settings.db_path.stem + ".mock_api_state.json")
        with MockApiServer(scenarios, slow_response=self.settings.mock_slow_response, state_file=state_file) as server:
            client = OrderApiClient(server.url, self.settings.api_timeout,
                                    retryable_status=self.settings.retry.retry_on_status)
            return fn(client)

    def _event(self, eid, stage, event, detail=None, order_id=None, row=None):
        self.db.add_event(eid, stage, event, detail, order_id, row)

    # ------------------------------------------------------------------- core
    def _execute(self, eid: str, path: Path, client: OrderApiClient, resuming: bool,
                 interrupt_after: int | None, previous: dict | None = None) -> RunResult:
        started = time.perf_counter()
        prior_duration = (previous or {}).get("duration_s") or 0.0
        stages: list[StageResult] = []
        extra = {"execution_id": eid}
        try:
            # 1. ingestion
            try:
                ing = ingest(path)
            except IngestionError as exc:
                log.error("Ingestion failed: %s %s", exc.code, exc.message, extra=extra)
                self.db.add_error(eid, "ingestion", "INGESTION", exc.code, exc.message)
                self._event(eid, "ingestion", "FAILED", exc.code)
                self.db.update_execution(eid, status="failed", finished_at=utc_now(), error_code=exc.code,
                                         error_message=exc.message,
                                         duration_s=round(prior_duration + time.perf_counter() - started, 3))
                return self._result(eid, stages)
            if resuming and previous and previous.get("input_sha256") and previous["input_sha256"] != ing.sha256:
                self.db.update_execution(eid, status="interrupted")
                raise WorkflowError(E_INPUT_CHANGED, "The input file changed since the interrupted run; resume refused")
            self.db.update_execution(eid, input_sha256=ing.sha256, input_format=ing.file_format,
                                     total_records=len(ing.records))
            stages.append(StageResult("ingestion", len(ing.records), len(ing.records),
                                      note=f"{ing.file_format.upper()} file, sha256 {ing.sha256[:12]}"))
            if not resuming:
                self._event(eid, "ingestion", "COMPLETED", f"{len(ing.records)} records")
            if ing.is_empty:
                log.warning("Input file contains no records", extra=extra)

            # 2-4. validation and duplicates
            validated = validate_all(ing.records, self.settings.rules, self.settings.today)
            stages.extend(self._validation_stages(validated))
            for vr in validated:
                if vr.is_valid:
                    continue
                self._record_rejection(eid, vr, resuming)

            # 5. idempotency against earlier executions
            to_send: list[ValidatedRecord] = []
            for vr in (v for v in validated if v.is_valid):
                mine = self.db.execution_order(eid, vr.order.order_id)
                if mine and mine["status"] in ("succeeded", "failed"):
                    continue  # finished earlier in this same execution (resume)
                existing = self.db.get_order(vr.order.order_id)
                if existing and existing["status"] == "succeeded":
                    if not (resuming and self._skip_logged(eid, vr.order.order_id)):
                        self._event(eid, "duplicate_detection", "SKIPPED_ALREADY_PROCESSED",
                                    f"confirmed earlier as {existing['confirmation_id']} in {existing['execution_id']}",
                                    vr.order.order_id, vr.record.row_number)
                        log.info("%s already processed (%s), skipped", vr.order.order_id,
                                 existing["confirmation_id"], extra=extra)
                    continue
                to_send.append(vr)

            # 5-7. API processing with retry, persisted order by order
            sent_ok = 0
            for vr in to_send:
                accepted, attempts, api_result = self._process_order(eid, vr, client, resuming)
                if not accepted:
                    continue
                sent_ok += 1
                if interrupt_after is not None and sent_ok >= interrupt_after:
                    # crash point: the API accepted the order but the result is not yet saved
                    raise WorkflowInterrupted(f"simulated interruption after {sent_ok} accepted order(s)")
                self._complete_order(eid, vr, attempts, api_result)
            stages.append(StageResult("api_processing", len(to_send),
                                      self._count(eid, "succeeded"), self._count(eid, "failed")))

            # 8. finalise
            self._finalise(eid, "completed", prior_duration + time.perf_counter() - started, len(ing.records))
            log.info("Execution %s completed", eid, extra=extra)
            result = self._result(eid, stages)
            if self.write_reports:
                result.report_dir = self.settings.reports_dir / eid
                export_reports(self.db, eid, result.report_dir)
            return result
        except WorkflowInterrupted as exc:
            log.warning("Execution interrupted: %s", exc, extra=extra)
            self._event(eid, "workflow", "INTERRUPTED", str(exc))
            self._store_counts(eid)
            self.db.update_execution(eid, status="interrupted",
                                     duration_s=round(prior_duration + time.perf_counter() - started, 3))
            return self._result(eid, stages)
        except WorkflowError:
            raise
        except Exception as exc:  # unexpected: record and re-raise
            log.exception("Unexpected failure", extra=extra)
            self.db.update_execution(eid, status="failed", finished_at=utc_now(), error_code=E_UNEXPECTED,
                                     error_message=f"{type(exc).__name__}: {exc}")
            raise

    def _validation_stages(self, validated: list[ValidatedRecord]) -> list[StageResult]:
        n = len(validated)
        ingest_bad = sum(1 for v in validated if any(i.category == "INGESTION" for i in v.issues))
        schema_bad = sum(1 for v in validated if v.order is None and not any(i.category == "INGESTION" for i in v.issues))
        rule_bad = sum(1 for v in validated if v.order is not None and any(i.category == "BUSINESS_RULE" for i in v.issues))
        dup_bad = sum(1 for v in validated if v.order is not None and any(i.category == "DUPLICATE" for i in v.issues))
        after_schema = n - ingest_bad - schema_bad
        after_rules = after_schema - rule_bad
        return [
            StageResult("schema_validation", n, after_schema, ingest_bad + schema_bad),
            StageResult("business_rules", after_schema, after_rules, rule_bad),
            StageResult("duplicate_detection", after_rules, after_rules - dup_bad, dup_bad),
        ]

    def _record_rejection(self, eid: str, vr: ValidatedRecord, resuming: bool) -> None:
        row = vr.record.row_number
        if resuming and self.db.rejected_exists(eid, row):
            return
        order_id = vr.order.order_id if vr.order else (vr.record.data.get("order_id") if isinstance(
            vr.record.data.get("order_id"), str) else None)
        stage_of = {"INGESTION": "ingestion", "SCHEMA": "schema_validation",
                    "BUSINESS_RULE": "business_rules", "DUPLICATE": "duplicate_detection"}
        for issue in vr.issues:
            self.db.add_error(eid, stage_of[issue.category], issue.category, issue.code, issue.message,
                              order_id=order_id, row_number=row, field=issue.field)
        self.db.add_rejected(eid, row, order_id, [i.code for i in vr.issues], [i.message for i in vr.issues],
                             vr.record.data)
        self._event(eid, stage_of[vr.issues[0].category], "REJECTED", ";".join(i.code for i in vr.issues), order_id, row)
        log.info("Row %s rejected: %s", row, ", ".join(i.code for i in vr.issues), extra={"execution_id": eid})

    def _skip_logged(self, eid: str, order_id: str) -> bool:
        return bool(self.db.scalar(
            "SELECT 1 FROM processing_events WHERE execution_id = ? AND order_id = ? AND event = 'SKIPPED_ALREADY_PROCESSED'",
            (eid, order_id)))

    def _process_order(self, eid: str, vr: ValidatedRecord, client: OrderApiClient,
                       resuming: bool) -> tuple[bool, int, ApiResult | None]:
        order = vr.order
        payload = order.api_payload()
        extra = {"execution_id": eid}
        prior = self.db.attempts_logged(eid, order.order_id) if resuming else 0
        policy = self.settings.retry
        if prior:
            policy = replace(policy, max_attempts=max(1, policy.max_attempts - prior))
            log.info("%s resumed after %s earlier attempt(s)", order.order_id, prior, extra=extra)
        self.db.start_order(eid, vr.record.row_number, payload)
        self._event(eid, "api_processing", "SENT", None, order.order_id, vr.record.row_number)

        def on_attempt(rec: AttemptRecord) -> None:
            n = prior + rec.attempt
            self.db.add_attempt(eid, order.order_id, n, rec.outcome, rec.error_code, rec.http_status, rec.message,
                                rec.delay_before_next, rec.duration_s)
            if rec.outcome != "success":
                category = "API_TRANSIENT" if rec.outcome == "retryable_error" else "API_PERMANENT"
                self.db.add_error(eid, "api_processing", category, rec.error_code, rec.message,
                                  order_id=order.order_id, row_number=vr.record.row_number,
                                  retryable=rec.outcome == "retryable_error", http_status=rec.http_status)
                if rec.delay_before_next:
                    log.warning("%s attempt %s failed (%s); retrying in %.2fs", order.order_id, n, rec.error_code,
                                rec.delay_before_next, extra=extra)
                    self._event(eid, "retry", "RETRY_SCHEDULED", f"attempt {n} {rec.error_code}",
                                order.order_id, vr.record.row_number)

        outcome = call_with_retry(lambda: client.submit_order(payload, idempotency_key=order.order_id),
                                  policy, sleep=self.sleep, on_attempt=on_attempt)
        attempts = prior + outcome.attempt_count
        if outcome.succeeded:
            return True, attempts, outcome.result
        err = outcome.error
        if outcome.exhausted:
            code, message = E_RETRY_EXHAUSTED, f"gave up after {attempts} attempts; last error {err.code}: {err.message}"
            self.db.add_error(eid, "retry", "RETRY_EXHAUSTED", code, message, order_id=order.order_id,
                              row_number=vr.record.row_number, http_status=err.http_status)
        else:
            code, message = err.code, err.message
        self.db.finish_order(eid, order.order_id, "failed", attempts, error_code=code, error_message=message)
        self._event(eid, "api_processing", "FAILED", code, order.order_id, vr.record.row_number)
        log.error("%s failed: %s", order.order_id, message, extra=extra)
        return False, attempts, None

    def _complete_order(self, eid: str, vr: ValidatedRecord, attempts: int, res: ApiResult) -> None:
        order_id = vr.order.order_id
        self.db.finish_order(eid, order_id, "succeeded", attempts, confirmation_id=res.confirmation_id,
                             api_duplicate=res.duplicate)
        detail = res.confirmation_id + (" (idempotent replay)" if res.duplicate else "")
        self._event(eid, "persistence", "SUCCEEDED", detail, order_id, vr.record.row_number)
        log.info("%s accepted as %s after %s attempt(s)%s", order_id, res.confirmation_id, attempts,
                 " [idempotent replay]" if res.duplicate else "", extra={"execution_id": eid})

    def _count(self, eid: str, status: str) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM execution_orders WHERE execution_id = ? AND status = ?",
                                  (eid, status)))

    def _store_counts(self, eid: str) -> None:
        """Write the current counts to the execution row (also used for partial, interrupted runs)."""
        rejected = self.db.scalar("SELECT COUNT(*) FROM rejected_records WHERE execution_id = ?", (eid,))
        skipped = self.db.scalar(
            "SELECT COUNT(DISTINCT order_id) FROM processing_events WHERE execution_id = ?"
            " AND event = 'SKIPPED_ALREADY_PROCESSED'", (eid,))
        retries = self.db.scalar("SELECT COUNT(*) FROM retry_history WHERE execution_id = ? AND attempt > 1", (eid,))
        self.db.update_execution(eid, succeeded=self._count(eid, "succeeded"), failed=self._count(eid, "failed"),
                                 rejected=rejected, skipped=skipped, retries=retries)

    def _finalise(self, eid: str, status: str, duration: float, total_records: int) -> None:
        self._store_counts(eid)
        self.db.update_execution(eid, status=status, finished_at=utc_now(), duration_s=round(duration, 3),
                                 total_records=total_records)
        self._event(eid, "workflow", status.upper())

    def _result(self, eid: str, stages: list[StageResult]) -> RunResult:
        summary = build_summary(self.db, eid)
        return RunResult(eid, summary["status"], summary, stages)
