"""Settings: loaded from config/settings.json, overridable with environment variables.

Environment variables (all optional):
    WFQA_DB_PATH          path of the SQLite database
    WFQA_REPORTS_DIR      folder for generated reports
    WFQA_LOG_DIR          folder for log files
    WFQA_API_URL          base URL of the order API, or "embedded" for the local mock API
    WFQA_API_TIMEOUT      request timeout in seconds
    WFQA_MAX_ATTEMPTS     maximum attempts per order (1 = no retries)
    WFQA_BACKOFF_BASE     first retry delay in seconds
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS_FILE = ROOT / "config" / "settings.json"


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential back-off: delay(n) = min(base * factor**(n-1), max)."""

    max_attempts: int = 3
    backoff_base: float = 0.2
    backoff_factor: float = 2.0
    backoff_max: float = 2.0
    retry_on_status: tuple[int, ...] = (429, 500, 502, 503, 504)

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.backoff_base < 0 or self.backoff_max < 0 or self.backoff_factor < 1:
            raise ValueError("back-off values must be non-negative and factor >= 1")

    def delay_after(self, attempt: int) -> float:
        """Seconds to wait after a failed attempt number `attempt` (1-based)."""
        return min(self.backoff_base * self.backoff_factor ** (attempt - 1), self.backoff_max)


@dataclass(frozen=True)
class BusinessRules:
    quantity_min: int = 1
    quantity_max: int = 100
    unit_price_min: Decimal = Decimal("0.01")
    unit_price_max: Decimal = Decimal("5000.00")
    order_total_max: Decimal = Decimal("25000.00")
    currencies: frozenset[str] = frozenset({"EUR", "USD", "GBP"})
    countries: frozenset[str] = frozenset({"BE", "DE", "ES", "FR", "GB", "IE", "IT", "KE", "NL", "PT", "US"})
    earliest_order_date: date = date(2024, 1, 1)
    catalog: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Settings:
    db_path: Path
    reports_dir: Path
    log_dir: Path
    api_url: str  # "embedded" starts the local mock API for the run
    api_timeout: float
    scenarios_file: Path | None
    mock_slow_response: float
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    rules: BusinessRules = field(default_factory=BusinessRules)
    as_of: date | None = None  # reference date for "future date" checks; None = today

    def with_overrides(self, **changes) -> Settings:
        return replace(self, **changes)

    @property
    def today(self) -> date:
        return self.as_of or date.today()


def _resolve(path: str | os.PathLike, base: Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else base / p


def load_catalog(path: Path) -> frozenset[str]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return frozenset(item["sku"] for item in data["products"])


def load_settings(path: Path | None = None, base_dir: Path | None = None, env: dict | None = None) -> Settings:
    """Load settings from JSON, then apply WFQA_* environment overrides."""
    path = Path(path) if path else DEFAULT_SETTINGS_FILE
    base = base_dir or ROOT
    env = os.environ if env is None else env
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)

    api = raw.get("api", {})
    r = raw.get("retry", {})
    br = raw.get("business_rules", {})

    retry = RetryPolicy(
        max_attempts=int(env.get("WFQA_MAX_ATTEMPTS", r.get("max_attempts", 3))),
        backoff_base=float(env.get("WFQA_BACKOFF_BASE", r.get("backoff_base_seconds", 0.2))),
        backoff_factor=float(r.get("backoff_factor", 2.0)),
        backoff_max=float(r.get("backoff_max_seconds", 2.0)),
        retry_on_status=tuple(int(s) for s in r.get("retry_on_status", (429, 500, 502, 503, 504))),
    )
    catalog_file = br.get("catalog_file")
    rules = BusinessRules(
        quantity_min=int(br.get("quantity_min", 1)),
        quantity_max=int(br.get("quantity_max", 100)),
        unit_price_min=Decimal(str(br.get("unit_price_min", "0.01"))),
        unit_price_max=Decimal(str(br.get("unit_price_max", "5000.00"))),
        order_total_max=Decimal(str(br.get("order_total_max", "25000.00"))),
        currencies=frozenset(br.get("currencies", ["EUR", "USD", "GBP"])),
        countries=frozenset(br.get("countries", BusinessRules().countries)),
        earliest_order_date=date.fromisoformat(br.get("earliest_order_date", "2024-01-01")),
        catalog=load_catalog(_resolve(catalog_file, base)) if catalog_file else frozenset(),
    )
    scenarios = env.get("WFQA_SCENARIOS_FILE", api.get("scenarios_file"))
    return Settings(
        db_path=_resolve(env.get("WFQA_DB_PATH", raw.get("database_path", "workflow.db")), base),
        reports_dir=_resolve(env.get("WFQA_REPORTS_DIR", raw.get("reports_dir", "reports")), base),
        log_dir=_resolve(env.get("WFQA_LOG_DIR", raw.get("log_dir", "logs")), base),
        api_url=env.get("WFQA_API_URL", api.get("base_url", "embedded")),
        api_timeout=float(env.get("WFQA_API_TIMEOUT", api.get("timeout_seconds", 1.0))),
        scenarios_file=_resolve(scenarios, base) if scenarios else None,
        mock_slow_response=float(api.get("mock_slow_response_seconds", 1.5)),
        retry=retry,
        rules=rules,
    )
