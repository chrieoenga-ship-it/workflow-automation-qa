"""Stages 2-4: schema validation, business-rule validation and duplicate detection.

Every problem has a stable error code (see docs/test_cases.md). All problems on
a record are collected, not only the first one, so the rejected-record report
tells the sender everything to fix in one pass.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator
from pydantic_core import PydanticCustomError

from .config import BusinessRules
from .ingestion import RawRecord

ORDER_ID_RE = re.compile(r"^ORD-\d{6}$")
SKU_RE = re.compile(r"^[A-Z]{3}-\d{4}$")
EMAIL_RE = re.compile(r"^[A-Za-z0-9_%+-]+(\.[A-Za-z0-9_%+-]+)*@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
INT_RE = re.compile(r"^[+-]?\d+$")
DECIMAL_RE = re.compile(r"^[+-]?\d+(\.\d+)?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Error codes
E_MISSING_FIELD = "E_MISSING_FIELD"
E_INVALID_TYPE = "E_INVALID_TYPE"
E_INVALID_ORDER_ID = "E_INVALID_ORDER_ID"
E_INVALID_NAME = "E_INVALID_NAME"
E_INVALID_EMAIL = "E_INVALID_EMAIL"
E_INVALID_SKU_FORMAT = "E_INVALID_SKU_FORMAT"
E_INVALID_CURRENCY_FORMAT = "E_INVALID_CURRENCY_FORMAT"
E_INVALID_DATE = "E_INVALID_DATE"
E_INVALID_COUNTRY_FORMAT = "E_INVALID_COUNTRY_FORMAT"
E_INVALID_QUANTITY = "E_INVALID_QUANTITY"
E_INVALID_PRICE = "E_INVALID_PRICE"
E_ORDER_TOTAL_LIMIT = "E_ORDER_TOTAL_LIMIT"
E_UNSUPPORTED_CURRENCY = "E_UNSUPPORTED_CURRENCY"
E_UNSUPPORTED_COUNTRY = "E_UNSUPPORTED_COUNTRY"
E_UNKNOWN_SKU = "E_UNKNOWN_SKU"
E_FUTURE_DATE = "E_FUTURE_DATE"
E_DATE_TOO_OLD = "E_DATE_TOO_OLD"
E_DUPLICATE_ORDER_ID = "E_DUPLICATE_ORDER_ID"
E_DUPLICATE_ORDER_CONTENT = "E_DUPLICATE_ORDER_CONTENT"
E_SCHEMA = "E_SCHEMA"


@dataclass(frozen=True)
class Issue:
    code: str
    field: str | None
    message: str
    category: str  # SCHEMA | BUSINESS_RULE | DUPLICATE | INGESTION


def _err(code: str, message: str) -> PydanticCustomError:
    return PydanticCustomError(code, message)


def _require(value: Any, name: str) -> Any:
    if value is None or (isinstance(value, str) and value.strip() == ""):
        raise _err(E_MISSING_FIELD, f"{name} is required")
    return value


def _require_str(value: Any, name: str) -> str:
    value = _require(value, name)
    if not isinstance(value, str):
        raise _err(E_INVALID_TYPE, f"{name} must be text, got {type(value).__name__}")
    return value.strip()


class Order(BaseModel):
    """A schema-valid order. Business rules are checked separately."""

    model_config = ConfigDict(frozen=True)

    order_id: str
    customer_name: str
    customer_email: str
    product_sku: str
    quantity: int
    unit_price: Decimal
    currency: str
    order_date: date
    country: str

    @property
    def total(self) -> Decimal:
        return (self.unit_price * self.quantity).quantize(Decimal("0.01"))

    def fingerprint(self) -> tuple:
        """Content key used to spot the same order submitted under two IDs."""
        return (self.customer_email.lower(), self.product_sku, self.quantity, self.unit_price, self.order_date)

    def api_payload(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "customer_name": self.customer_name,
            "customer_email": self.customer_email,
            "product_sku": self.product_sku,
            "quantity": self.quantity,
            "unit_price": str(self.unit_price),
            "currency": self.currency,
            "order_date": self.order_date.isoformat(),
            "country": self.country,
            "total": str(self.total),
        }

    @field_validator("order_id", mode="before")
    @classmethod
    def _order_id(cls, v):
        v = _require_str(v, "order_id")
        if not ORDER_ID_RE.match(v):
            raise _err(E_INVALID_ORDER_ID, "order_id must look like ORD-000123")
        return v

    @field_validator("customer_name", mode="before")
    @classmethod
    def _name(cls, v):
        v = _require_str(v, "customer_name")
        if not 2 <= len(v) <= 100:
            raise _err(E_INVALID_NAME, "customer_name must be 2 to 100 characters")
        return v

    @field_validator("customer_email", mode="before")
    @classmethod
    def _email(cls, v):
        v = _require_str(v, "customer_email")
        if len(v) > 254 or not EMAIL_RE.match(v):
            raise _err(E_INVALID_EMAIL, "customer_email is not a valid email address")
        return v

    @field_validator("product_sku", mode="before")
    @classmethod
    def _sku(cls, v):
        v = _require_str(v, "product_sku").upper()
        if not SKU_RE.match(v):
            raise _err(E_INVALID_SKU_FORMAT, "product_sku must look like ABC-1234")
        return v

    @field_validator("quantity", mode="before")
    @classmethod
    def _quantity(cls, v):
        v = _require(v, "quantity")
        if isinstance(v, bool):
            raise _err(E_INVALID_TYPE, "quantity must be a whole number, got a boolean")
        if isinstance(v, int):
            return v
        if isinstance(v, float) and math.isfinite(v) and v.is_integer():
            return int(v)
        if isinstance(v, str) and INT_RE.match(v.strip()):
            return int(v.strip())
        raise _err(E_INVALID_TYPE, f"quantity must be a whole number, got {v!r}")

    @field_validator("unit_price", mode="before")
    @classmethod
    def _price(cls, v):
        v = _require(v, "unit_price")
        if isinstance(v, bool):
            raise _err(E_INVALID_TYPE, "unit_price must be a number, got a boolean")
        if isinstance(v, int):
            return Decimal(v)
        if isinstance(v, float):
            if not math.isfinite(v):
                raise _err(E_INVALID_TYPE, "unit_price must be a finite number")
            return Decimal(str(v))
        if isinstance(v, str) and DECIMAL_RE.match(v.strip()):
            try:
                return Decimal(v.strip())
            except InvalidOperation:  # pragma: no cover - regex already guards this
                pass
        raise _err(E_INVALID_TYPE, f"unit_price must be a number, got {v!r}")

    @field_validator("currency", mode="before")
    @classmethod
    def _currency(cls, v):
        v = _require_str(v, "currency").upper()
        if not re.fullmatch(r"[A-Z]{3}", v):
            raise _err(E_INVALID_CURRENCY_FORMAT, "currency must be a 3-letter ISO 4217 code")
        return v

    @field_validator("order_date", mode="before")
    @classmethod
    def _date(cls, v):
        v = _require_str(v, "order_date")
        if not DATE_RE.match(v):
            raise _err(E_INVALID_DATE, "order_date must be YYYY-MM-DD")
        try:
            return date.fromisoformat(v)
        except ValueError:
            raise _err(E_INVALID_DATE, f"order_date {v} is not a real calendar date") from None

    @field_validator("country", mode="before")
    @classmethod
    def _country(cls, v):
        v = _require_str(v, "country").upper()
        if not re.fullmatch(r"[A-Z]{2}", v):
            raise _err(E_INVALID_COUNTRY_FORMAT, "country must be a 2-letter ISO 3166 code")
        return v


def validate_schema(data: dict[str, Any]) -> tuple[Order | None, list[Issue]]:
    try:
        return Order(**data), []
    except ValidationError as exc:
        issues = []
        for e in exc.errors():
            field_name = str(e["loc"][0]) if e.get("loc") else None
            code = e["type"] if e["type"].startswith("E_") else E_SCHEMA
            issues.append(Issue(code, field_name, e["msg"], "SCHEMA"))
        return None, issues


def check_business_rules(order: Order, rules: BusinessRules, today: date) -> list[Issue]:
    issues: list[Issue] = []

    def add(code, fld, msg):
        issues.append(Issue(code, fld, msg, "BUSINESS_RULE"))

    if not rules.quantity_min <= order.quantity <= rules.quantity_max:
        add(E_INVALID_QUANTITY, "quantity", f"quantity {order.quantity} is outside {rules.quantity_min}-{rules.quantity_max}")
    if not rules.unit_price_min <= order.unit_price <= rules.unit_price_max:
        add(E_INVALID_PRICE, "unit_price", f"unit_price {order.unit_price} is outside {rules.unit_price_min}-{rules.unit_price_max}")
    elif order.unit_price.as_tuple().exponent < -2:
        add(E_INVALID_PRICE, "unit_price", f"unit_price {order.unit_price} has more than 2 decimal places")
    if not issues and order.total > rules.order_total_max:
        add(E_ORDER_TOTAL_LIMIT, "unit_price", f"order total {order.total} exceeds the limit of {rules.order_total_max}")
    if order.currency not in rules.currencies:
        add(E_UNSUPPORTED_CURRENCY, "currency", f"currency {order.currency} is not accepted")
    if order.country not in rules.countries:
        add(E_UNSUPPORTED_COUNTRY, "country", f"country {order.country} is not served")
    if rules.catalog and order.product_sku not in rules.catalog:
        add(E_UNKNOWN_SKU, "product_sku", f"product_sku {order.product_sku} is not in the catalogue")
    if order.order_date > today:
        add(E_FUTURE_DATE, "order_date", f"order_date {order.order_date} is in the future")
    elif order.order_date < rules.earliest_order_date:
        add(E_DATE_TOO_OLD, "order_date", f"order_date {order.order_date} is before {rules.earliest_order_date}")
    return issues


@dataclass
class ValidatedRecord:
    record: RawRecord
    order: Order | None
    issues: list[Issue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return self.order is not None and not self.issues


def validate_record(record: RawRecord, rules: BusinessRules, today: date) -> ValidatedRecord:
    if record.row_error:
        code, msg = record.row_error
        return ValidatedRecord(record, None, [Issue(code, None, msg, "INGESTION")])
    order, issues = validate_schema(record.data)
    if order is None:
        return ValidatedRecord(record, None, issues)
    rule_issues = check_business_rules(order, rules, today)
    return ValidatedRecord(record, order, rule_issues)


def find_duplicates(records: list[ValidatedRecord]) -> None:
    """Mark later copies among valid records (in input order). Mutates the records."""
    seen_ids: dict[str, int] = {}
    seen_content: dict[tuple, str] = {}
    for vr in records:
        if not vr.is_valid:
            continue
        order = vr.order
        if order.order_id in seen_ids:
            vr.issues.append(Issue(E_DUPLICATE_ORDER_ID, "order_id",
                                   f"order_id {order.order_id} already appeared in row {seen_ids[order.order_id]}",
                                   "DUPLICATE"))
            continue
        fp = order.fingerprint()
        if fp in seen_content:
            vr.issues.append(Issue(E_DUPLICATE_ORDER_CONTENT, None,
                                   f"same customer, product, quantity, price and date as {seen_content[fp]}",
                                   "DUPLICATE"))
            continue
        seen_ids[order.order_id] = vr.record.row_number
        seen_content[fp] = order.order_id


def validate_all(records: list[RawRecord], rules: BusinessRules, today: date) -> list[ValidatedRecord]:
    validated = [validate_record(r, rules, today) for r in records]
    find_duplicates(validated)
    return validated
