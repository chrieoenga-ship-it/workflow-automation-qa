"""Retry with exponential back-off for transient API failures only.

Permanent failures (validation rejections, HTTP 4xx other than 429) are never
retried. The sleep function is injectable so tests run instantly.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from .api_client import ApiError
from .config import RetryPolicy

T = TypeVar("T")

E_RETRY_EXHAUSTED = "E_RETRY_EXHAUSTED"


@dataclass
class AttemptRecord:
    attempt: int
    outcome: str  # success | retryable_error | permanent_error
    error_code: str | None = None
    http_status: int | None = None
    message: str | None = None
    delay_before_next: float = 0.0
    duration_s: float = 0.0


@dataclass
class RetryOutcome:
    result: object | None
    error: ApiError | None
    attempts: list[AttemptRecord] = field(default_factory=list)
    exhausted: bool = False

    @property
    def succeeded(self) -> bool:
        return self.error is None

    @property
    def attempt_count(self) -> int:
        return len(self.attempts)

    @property
    def retries(self) -> int:
        return max(0, len(self.attempts) - 1)


def call_with_retry(func: Callable[[], T], policy: RetryPolicy, sleep: Callable[[float], None] = time.sleep,
                    on_attempt: Callable[[AttemptRecord], None] | None = None) -> RetryOutcome:
    outcome = RetryOutcome(result=None, error=None)
    for attempt in range(1, policy.max_attempts + 1):
        started = time.perf_counter()
        try:
            result = func()
        except ApiError as err:
            duration = time.perf_counter() - started
            last = attempt == policy.max_attempts
            rec = AttemptRecord(
                attempt=attempt,
                outcome="retryable_error" if err.retryable else "permanent_error",
                error_code=err.code, http_status=err.http_status, message=err.message,
                delay_before_next=0.0 if (last or not err.retryable) else policy.delay_after(attempt),
                duration_s=round(duration, 4),
            )
            outcome.attempts.append(rec)
            if on_attempt:
                on_attempt(rec)
            outcome.error = err
            if not err.retryable:
                return outcome
            if last:
                outcome.exhausted = True
                return outcome
            sleep(rec.delay_before_next)
            continue
        rec = AttemptRecord(attempt=attempt, outcome="success", duration_s=round(time.perf_counter() - started, 4))
        outcome.attempts.append(rec)
        if on_attempt:
            on_attempt(rec)
        outcome.result = result
        outcome.error = None
        return outcome
    return outcome  # pragma: no cover - loop always returns
