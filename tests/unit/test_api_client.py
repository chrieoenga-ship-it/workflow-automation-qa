"""Unit tests: HTTP response classification in the API client (requests mocked)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from src.api_client import ApiError, OrderApiClient


def response(status, body=None, text=None, reason="Reason"):
    r = MagicMock(spec=requests.Response)
    r.status_code = status
    r.reason = reason
    if body is not None:
        r.json.return_value = body
    else:
        r.json.side_effect = ValueError("no json")
    return r


def client_with(resp=None, exc=None):
    session = MagicMock(spec=requests.Session)
    if exc:
        session.post.side_effect = exc
    else:
        session.post.return_value = resp
    return OrderApiClient("http://api.test", timeout=0.5, session=session), session


def test_created_response():
    c, session = client_with(response(201, {"confirmation_id": "CNF-1", "duplicate": False}))
    res = c.submit_order({"order_id": "ORD-000001"}, idempotency_key="ORD-000001")
    assert (res.confirmation_id, res.http_status, res.duplicate) == ("CNF-1", 201, False)
    _, kwargs = session.post.call_args
    assert kwargs["headers"]["Idempotency-Key"] == "ORD-000001" and kwargs["timeout"] == 0.5


def test_idempotent_replay_response():
    c, _ = client_with(response(200, {"confirmation_id": "CNF-1", "duplicate": True}))
    assert c.submit_order({}, "k").duplicate is True


@pytest.mark.parametrize("status,code,retryable", [
    (400, "E_API_HTTP_4XX", False), (401, "E_API_HTTP_4XX", False), (404, "E_API_HTTP_4XX", False),
    (409, "E_API_HTTP_4XX", False), (422, "E_API_REJECTED", False), (429, "E_API_RATE_LIMITED", True),
    (500, "E_API_HTTP_5XX", True), (502, "E_API_HTTP_5XX", True), (503, "E_API_HTTP_5XX", True),
    (504, "E_API_HTTP_5XX", True), (501, "E_API_HTTP_5XX", False),
])
def test_http_errors_are_classified(status, code, retryable):
    c, _ = client_with(response(status, {"error": "X"}))
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert (exc.value.code, exc.value.retryable, exc.value.http_status) == (code, retryable, status)


def test_error_without_json_body_uses_reason():
    c, _ = client_with(response(503, None, reason="Service Unavailable"))
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert "Service Unavailable" in exc.value.message


def test_timeout_is_retryable():
    c, _ = client_with(exc=requests.Timeout())
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert exc.value.code == "E_API_TIMEOUT" and exc.value.retryable and exc.value.http_status is None


def test_connection_error_is_retryable():
    c, _ = client_with(exc=requests.ConnectionError())
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert exc.value.code == "E_API_CONNECTION" and exc.value.retryable


def test_other_request_errors_are_permanent():
    c, _ = client_with(exc=requests.TooManyRedirects())
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert not exc.value.retryable


@pytest.mark.parametrize("body", [{}, {"confirmation_id": ""}, {"confirmation_id": 5}, None])
def test_success_without_confirmation_is_a_bad_response(body):
    c, _ = client_with(response(201, body))
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert exc.value.code == "E_API_BAD_RESPONSE" and not exc.value.retryable


def test_json_array_body_is_handled():
    c, _ = client_with(response(500, ["unexpected"]))
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert exc.value.code == "E_API_HTTP_5XX"


def test_custom_retryable_status_set():
    c = OrderApiClient("http://api.test", session=MagicMock(spec=requests.Session), retryable_status=(503,))
    c.session.post.return_value = response(500, {})
    with pytest.raises(ApiError) as exc:
        c.submit_order({}, "k")
    assert not exc.value.retryable


@pytest.mark.parametrize("url", ["api.test", "ftp://api.test", ""])
def test_invalid_base_url(url):
    with pytest.raises(ValueError):
        OrderApiClient(url)


def test_health_false_on_connection_error():
    c, session = client_with()
    session.get.side_effect = requests.ConnectionError()
    assert c.health() is False
