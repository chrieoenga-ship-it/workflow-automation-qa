"""Integration tests: the API client against the running mock API (real HTTP on localhost)."""

from __future__ import annotations

import pytest
import requests

from mock_api.server import load_scenarios
from src.api_client import ApiError, OrderApiClient
from src.config import RetryPolicy
from src.retry import call_with_retry
from tests.conftest import FAST_TIMEOUT, make_order

PAYLOAD = dict(make_order(1), total="199.80")


def client(server):
    return OrderApiClient(server.url, timeout=FAST_TIMEOUT)


def test_health(mock_api):
    assert client(mock_api()).health()


def test_order_is_created_with_confirmation(mock_api):
    server = mock_api()
    res = client(server).submit_order(PAYLOAD, "ORD-000001")
    assert res.http_status == 201 and res.confirmation_id.startswith("CNF-") and not res.duplicate
    assert server.state.stats()["created"] == 1


def test_same_idempotency_key_returns_same_confirmation(mock_api):
    server = mock_api()
    c = client(server)
    first = c.submit_order(PAYLOAD, "ORD-000001")
    second = c.submit_order(PAYLOAD, "ORD-000001")
    assert second.http_status == 200 and second.duplicate and second.confirmation_id == first.confirmation_id
    assert server.state.stats()["created"] == 1 and server.state.stats()["duplicates"] == 1


@pytest.mark.parametrize("step,code,retryable", [
    ("500", "E_API_HTTP_5XX", True), ("502", "E_API_HTTP_5XX", True), ("503", "E_API_HTTP_5XX", True),
    ("504", "E_API_HTTP_5XX", True), ("429", "E_API_RATE_LIMITED", True), ("400", "E_API_HTTP_4XX", False),
    ("409", "E_API_HTTP_4XX", False), ("422", "E_API_REJECTED", False),
])
def test_scripted_http_errors(mock_api, step, code, retryable):
    server = mock_api({"ORD-000001": [step]})
    with pytest.raises(ApiError) as exc:
        client(server).submit_order(PAYLOAD, "ORD-000001")
    assert exc.value.code == code and exc.value.retryable is retryable and exc.value.http_status == int(step)
    assert server.state.stats()["created"] == 0


def test_dropped_connection(mock_api):
    server = mock_api({"ORD-000001": ["drop"]})
    with pytest.raises(ApiError) as exc:
        client(server).submit_order(PAYLOAD, "ORD-000001")
    assert exc.value.code == "E_API_CONNECTION" and exc.value.retryable


@pytest.mark.slow
def test_real_timeout(mock_api):
    server = mock_api({"ORD-000001": ["timeout"]})
    with pytest.raises(ApiError) as exc:
        client(server).submit_order(PAYLOAD, "ORD-000001")
    assert exc.value.code == "E_API_TIMEOUT" and exc.value.retryable
    # the API stored the order even though the client gave up: outcome unknown to the client
    assert server.state.stats()["created"] == 1


@pytest.mark.slow
def test_timeout_then_retry_returns_original_confirmation(mock_api, no_sleep):
    server = mock_api({"ORD-000001": ["timeout", "ok"]})
    c = client(server)
    out = call_with_retry(lambda: c.submit_order(PAYLOAD, "ORD-000001"), RetryPolicy(max_attempts=3), sleep=no_sleep)
    assert out.succeeded and out.attempt_count == 2 and out.result.duplicate
    assert server.state.stats()["created"] == 1  # no double order


def test_transient_errors_recover_within_retry_limit(mock_api, no_sleep):
    server = mock_api({"ORD-000001": ["503", "503", "ok"]})
    c = client(server)
    out = call_with_retry(lambda: c.submit_order(PAYLOAD, "ORD-000001"), RetryPolicy(max_attempts=3), sleep=no_sleep)
    assert out.succeeded and out.attempt_count == 3 and server.state.stats()["requests"] == 3


def test_retry_limit_stops_requests(mock_api, no_sleep):
    server = mock_api({"ORD-000001": ["503"]})
    c = client(server)
    out = call_with_retry(lambda: c.submit_order(PAYLOAD, "ORD-000001"), RetryPolicy(max_attempts=3), sleep=no_sleep)
    assert out.exhausted and server.state.stats()["requests"] == 3


def test_missing_idempotency_key_is_rejected(mock_api):
    server = mock_api()
    r = requests.post(f"{server.url}/orders", json=PAYLOAD, timeout=2)
    assert r.status_code == 400 and r.json()["error"] == "E_MISSING_IDEMPOTENCY_KEY"


@pytest.mark.parametrize("body,error", [(b"{not json", "E_BAD_JSON"), (b'{"order_id": "ORD-000001"}', "E_MISSING_FIELDS"),
                                        (b"[1, 2]", "E_MISSING_FIELDS")])
def test_malformed_requests_are_rejected(mock_api, body, error):
    server = mock_api()
    r = requests.post(f"{server.url}/orders", data=body, headers={"Idempotency-Key": "k",
                                                                  "Content-Type": "application/json"}, timeout=2)
    assert r.status_code == 400 and r.json()["error"] == error


def test_unknown_route(mock_api):
    assert requests.get(f"{mock_api().url}/nope", timeout=2).status_code == 404


def test_accepted_orders_survive_restart_with_state_file(mock_api, tmp_path):
    state = tmp_path / "api_state.json"
    first = client(mock_api(state_file=state)).submit_order(PAYLOAD, "ORD-000001")
    second = client(mock_api(state_file=state)).submit_order(PAYLOAD, "ORD-000001")
    assert second.duplicate and second.confirmation_id == first.confirmation_id


def test_scenarios_file_validation(tmp_path):
    good = tmp_path / "good.json"
    good.write_text('{"_comment": "x", "ORD-000001": ["503", "ok"], "ORD-000002": "422"}', encoding="utf-8")
    assert load_scenarios(good) == {"ORD-000001": ["503", "ok"], "ORD-000002": ["422"]}
    bad = tmp_path / "bad.json"
    bad.write_text('{"ORD-000001": ["explode"]}', encoding="utf-8")
    with pytest.raises(ValueError):
        load_scenarios(bad)
    assert load_scenarios(None) == {}
