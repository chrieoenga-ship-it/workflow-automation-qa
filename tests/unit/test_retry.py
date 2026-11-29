"""Unit tests: retry policy and back-off."""

from __future__ import annotations

import pytest

from src.api_client import ApiError
from src.config import RetryPolicy
from src.retry import call_with_retry


def transient(code="E_API_HTTP_5XX", status=503):
    return ApiError(code, "transient", retryable=True, http_status=status)


def permanent(code="E_API_REJECTED", status=422):
    return ApiError(code, "permanent", retryable=False, http_status=status)


def scripted(*steps):
    """Callable that raises or returns the given steps in order."""
    it = iter(steps)
    calls = []

    def fn():
        calls.append(1)
        step = next(it)
        if isinstance(step, Exception):
            raise step
        return step

    fn.calls = calls
    return fn


POLICY = RetryPolicy(max_attempts=3, backoff_base=0.5, backoff_factor=2.0, backoff_max=10.0)


def test_success_on_first_attempt(no_sleep):
    out = call_with_retry(scripted("ok"), POLICY, sleep=no_sleep)
    assert out.succeeded and out.result == "ok" and out.attempt_count == 1 and out.retries == 0
    assert no_sleep.calls == []


def test_transient_failure_then_success(no_sleep):
    fn = scripted(transient(), transient(), "ok")
    out = call_with_retry(fn, POLICY, sleep=no_sleep)
    assert out.succeeded and out.attempt_count == 3 and out.retries == 2
    assert [a.outcome for a in out.attempts] == ["retryable_error", "retryable_error", "success"]


def test_maximum_attempts_is_respected(no_sleep):
    fn = scripted(*[transient()] * 10)
    out = call_with_retry(fn, POLICY, sleep=no_sleep)
    assert not out.succeeded and out.exhausted
    assert len(fn.calls) == 3 and out.attempt_count == 3
    assert out.error.code == "E_API_HTTP_5XX"


def test_permanent_error_is_not_retried(no_sleep):
    fn = scripted(permanent(), "never reached")
    out = call_with_retry(fn, POLICY, sleep=no_sleep)
    assert not out.succeeded and not out.exhausted
    assert len(fn.calls) == 1 and no_sleep.calls == []
    assert out.attempts[0].outcome == "permanent_error"


def test_permanent_error_after_transient_stops_retrying(no_sleep):
    fn = scripted(transient(), permanent(), "never")
    out = call_with_retry(fn, POLICY, sleep=no_sleep)
    assert len(fn.calls) == 2 and out.error.code == "E_API_REJECTED" and not out.exhausted


def test_exponential_backoff_delays(no_sleep):
    policy = RetryPolicy(max_attempts=4, backoff_base=0.5, backoff_factor=2.0, backoff_max=10.0)
    call_with_retry(scripted(*[transient()] * 4), policy, sleep=no_sleep)
    assert no_sleep.calls == [0.5, 1.0, 2.0]  # no sleep after the last attempt


def test_backoff_is_capped(no_sleep):
    policy = RetryPolicy(max_attempts=5, backoff_base=1.0, backoff_factor=3.0, backoff_max=2.5)
    call_with_retry(scripted(*[transient()] * 5), policy, sleep=no_sleep)
    assert no_sleep.calls == [1.0, 2.5, 2.5, 2.5]


def test_single_attempt_policy_means_no_retry(no_sleep):
    fn = scripted(transient(), "ok")
    out = call_with_retry(fn, RetryPolicy(max_attempts=1), sleep=no_sleep)
    assert len(fn.calls) == 1 and out.exhausted and no_sleep.calls == []


def test_on_attempt_callback_sees_every_attempt(no_sleep):
    seen = []
    call_with_retry(scripted(transient(status=429, code="E_API_RATE_LIMITED"), "ok"), POLICY,
                    sleep=no_sleep, on_attempt=seen.append)
    assert [(a.attempt, a.outcome, a.http_status) for a in seen] == [(1, "retryable_error", 429), (2, "success", None)]
    assert seen[0].delay_before_next == 0.5


def test_non_api_exceptions_are_not_swallowed(no_sleep):
    def boom():
        raise RuntimeError("bug")
    with pytest.raises(RuntimeError):
        call_with_retry(boom, POLICY, sleep=no_sleep)


@pytest.mark.parametrize("kwargs", [{"max_attempts": 0}, {"backoff_base": -1}, {"backoff_factor": 0.5}])
def test_invalid_policy_rejected(kwargs):
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)


def test_delay_after_formula():
    p = RetryPolicy(backoff_base=0.2, backoff_factor=2.0, backoff_max=2.0)
    assert [p.delay_after(n) for n in (1, 2, 3, 4, 5)] == [0.2, 0.4, 0.8, 1.6, 2.0]
