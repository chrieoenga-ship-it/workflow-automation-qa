"""Client for the order-fulfilment REST API.

Every failure becomes an ApiError with a category, an error code and a
`retryable` flag, so the retry layer never has to inspect raw exceptions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

E_API_TIMEOUT = "E_API_TIMEOUT"
E_API_CONNECTION = "E_API_CONNECTION"
E_API_HTTP_4XX = "E_API_HTTP_4XX"
E_API_HTTP_5XX = "E_API_HTTP_5XX"
E_API_RATE_LIMITED = "E_API_RATE_LIMITED"
E_API_REJECTED = "E_API_REJECTED"
E_API_BAD_RESPONSE = "E_API_BAD_RESPONSE"

DEFAULT_RETRYABLE_STATUS = (429, 500, 502, 503, 504)


@dataclass
class ApiResult:
    confirmation_id: str
    http_status: int
    duplicate: bool  # True when the API had already accepted this idempotency key


class ApiError(Exception):
    def __init__(self, code: str, message: str, retryable: bool, http_status: int | None = None, category: str = "API"):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.http_status = http_status
        self.category = category

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"ApiError({self.code}, status={self.http_status}, retryable={self.retryable})"


class OrderApiClient:
    def __init__(self, base_url: str, timeout: float = 1.0, session: requests.Session | None = None,
                 retryable_status: tuple[int, ...] = DEFAULT_RETRYABLE_STATUS):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError(f"API base URL must start with http:// or https://, got {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.retryable_status = set(retryable_status)

    def health(self) -> bool:
        try:
            r = self.session.get(f"{self.base_url}/health", timeout=self.timeout)
            return r.status_code == 200
        except requests.RequestException:
            return False

    def submit_order(self, payload: dict[str, Any], idempotency_key: str) -> ApiResult:
        url = f"{self.base_url}/orders"
        try:
            resp = self.session.post(url, json=payload, timeout=self.timeout,
                                     headers={"Idempotency-Key": idempotency_key})
        except requests.Timeout:
            raise ApiError(E_API_TIMEOUT, f"No response within {self.timeout}s", retryable=True) from None
        except requests.ConnectionError as exc:
            raise ApiError(E_API_CONNECTION, f"Connection failed: {type(exc).__name__}", retryable=True) from None
        except requests.RequestException as exc:
            raise ApiError(E_API_CONNECTION, f"Request failed: {type(exc).__name__}", retryable=False) from None
        return self._interpret(resp)

    def _interpret(self, resp: requests.Response) -> ApiResult:
        status = resp.status_code
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        if status in (200, 201):
            confirmation = body.get("confirmation_id")
            if not isinstance(confirmation, str) or not confirmation:
                raise ApiError(E_API_BAD_RESPONSE, "Success response without a confirmation_id",
                               retryable=False, http_status=status)
            return ApiResult(confirmation, status, bool(body.get("duplicate", False)))
        detail = body.get("error") or body.get("message") or resp.reason or "error"
        if status == 429:
            code = E_API_RATE_LIMITED
        elif status >= 500:
            code = E_API_HTTP_5XX
        elif status == 422:
            code = E_API_REJECTED
        else:
            code = E_API_HTTP_4XX
        retryable = status in self.retryable_status
        raise ApiError(code, f"HTTP {status}: {detail}", retryable=retryable, http_status=status)
