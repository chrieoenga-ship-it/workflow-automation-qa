"""Unit tests: settings loading and environment overrides."""

from __future__ import annotations

import json
from decimal import Decimal

from src.config import ROOT, load_settings


def test_default_settings_load():
    s = load_settings(env={})
    assert s.api_url == "embedded"
    assert s.retry.max_attempts == 3
    assert s.rules.quantity_max == 100
    assert s.rules.order_total_max == Decimal("25000.00")
    assert "KBD-1001" in s.rules.catalog and len(s.rules.catalog) == 12
    assert s.db_path == ROOT / "workflow.db"


def test_environment_overrides(tmp_path):
    env = {"WFQA_DB_PATH": str(tmp_path / "x.db"), "WFQA_API_URL": "http://localhost:9999",
           "WFQA_API_TIMEOUT": "2.5", "WFQA_MAX_ATTEMPTS": "5", "WFQA_BACKOFF_BASE": "0.1",
           "WFQA_REPORTS_DIR": str(tmp_path / "r"), "WFQA_LOG_DIR": str(tmp_path / "l")}
    s = load_settings(env=env)
    assert s.db_path == tmp_path / "x.db" and s.api_url == "http://localhost:9999"
    assert s.api_timeout == 2.5 and s.retry.max_attempts == 5 and s.retry.backoff_base == 0.1
    assert s.reports_dir == tmp_path / "r" and s.log_dir == tmp_path / "l"


def test_custom_settings_file_with_relative_paths(tmp_path):
    cfg = tmp_path / "settings.json"
    cfg.write_text(json.dumps({"database_path": "data/my.db", "retry": {"max_attempts": 2},
                               "business_rules": {"quantity_max": 10, "currencies": ["EUR"]}}), encoding="utf-8")
    s = load_settings(cfg, base_dir=tmp_path, env={})
    assert s.db_path == tmp_path / "data" / "my.db"
    assert s.retry.max_attempts == 2 and s.rules.quantity_max == 10 and s.rules.currencies == frozenset({"EUR"})
    assert s.rules.catalog == frozenset()  # no catalogue configured: SKU existence not checked


def test_today_uses_as_of_when_set(settings):
    assert settings.today.isoformat() == "2026-11-29"
