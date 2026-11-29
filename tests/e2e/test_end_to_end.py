"""End-to-end tests: the command-line interface on the full synthetic data set.

Every one of the 195 input rows is compared with data/expected/expected_outcomes.csv
(status, error codes and number of API attempts), so a regression anywhere in
the pipeline shows up as a specific row.
"""

from __future__ import annotations

import csv
import json
import subprocess
import sys

import pytest

from src.cli import main
from src.database import Database
from tests.conftest import ROOT

ORDERS = ROOT / "data" / "input" / "orders.csv"
EXPECTED = ROOT / "data" / "expected" / "expected_outcomes.csv"
EXPECTED_SUMMARY = json.loads((ROOT / "data" / "expected" / "expected_summary.json").read_text(encoding="utf-8"))


@pytest.fixture
def env(tmp_path):
    """A settings file whose database, reports and logs live in tmp_path, with short timeouts."""
    cfg = json.loads((ROOT / "config" / "settings.json").read_text(encoding="utf-8"))
    cfg["database_path"] = str(tmp_path / "e2e.db")
    cfg["reports_dir"] = str(tmp_path / "reports")
    cfg["log_dir"] = str(tmp_path / "logs")
    cfg["api"].update(timeout_seconds=0.3, mock_slow_response_seconds=0.6)
    cfg["retry"].update(backoff_base_seconds=0.01, backoff_max_seconds=0.05)
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return {"config": str(path), "db": tmp_path / "e2e.db", "reports": tmp_path / "reports", "logs": tmp_path / "logs"}


def cli(env, *args):
    return main(["--config", env["config"], *args])


def latest(env):
    with Database(env["db"]) as db:
        return db.latest_execution()


def actual_outcomes(db: Database, eid: str) -> dict[int, tuple[str, str, int]]:
    out = {}
    for r in db.query("SELECT row_number, status, error_code, attempts FROM execution_orders WHERE execution_id = ?", (eid,)):
        out[r["row_number"]] = (r["status"], r["error_code"] or "", r["attempts"])
    for r in db.query("SELECT row_number, error_codes FROM rejected_records WHERE execution_id = ?", (eid,)):
        out[r["row_number"]] = ("rejected", ";".join(sorted(r["error_codes"].split(";"))), 0)
    return out


def expected_outcomes() -> dict[int, tuple[str, str, int]]:
    with open(EXPECTED, encoding="utf-8") as fh:
        return {int(r["row_number"]): (r["expected_status"], ";".join(sorted(filter(None, r["expected_codes"].split(";")))),
                                       int(r["expected_attempts"])) for r in csv.DictReader(fh)}


def test_full_run_matches_every_expected_outcome(env, capsys):
    assert cli(env, "run", str(ORDERS), "--quiet") == 0
    ex = latest(env)
    with Database(env["db"]) as db:
        actual = actual_outcomes(db, ex["execution_id"])
        checks = db.run_checks()
    expected = expected_outcomes()
    assert len(expected) == 195
    mismatches = {row: (expected[row], actual.get(row)) for row in expected if actual.get(row) != expected[row]}
    assert mismatches == {}
    assert all(rows == [] for rows in checks.values())
    out = capsys.readouterr().out
    assert "COMPLETED" in out and "succeeded 144" in out


def test_full_run_summary_matches_expected_summary(env):
    cli(env, "run", str(ORDERS), "--quiet")
    ex = latest(env)
    got = {"records": ex["total_records"], "succeeded": ex["succeeded"], "failed": ex["failed"],
           "rejected": ex["rejected"], "skipped_already_processed": ex["skipped"], "retries": ex["retries"]}
    want = {k: EXPECTED_SUMMARY[k] for k in got}
    assert got == want
    assert ex["status"] == "completed" and ex["duration_s"] > 0


def test_reports_and_log_file_are_created(env):
    cli(env, "run", str(ORDERS), "--quiet")
    eid = latest(env)["execution_id"]
    report_dir = env["reports"] / eid
    assert len(list(report_dir.iterdir())) == 12
    summary = json.loads((report_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["totals"]["succeeded"] == 144
    log_text = (env["logs"] / f"{eid}.log").read_text(encoding="utf-8")
    assert "retrying in" in log_text and "gave up after 3 attempts" in log_text and "completed" in log_text


def test_second_run_skips_processed_orders_and_only_retries_failures(env):
    cli(env, "run", str(ORDERS), "--quiet")
    cli(env, "run", str(ORDERS), "--quiet")
    ex = latest(env)
    assert (ex["succeeded"], ex["failed"], ex["rejected"], ex["skipped"]) == (0, 6, 45, 144)
    with Database(env["db"]) as db:
        assert db.scalar("SELECT COUNT(*) FROM orders WHERE status = 'succeeded'") == 144
        first = db.list_executions()[-1]
        # the first execution still reports its own 6 failures after the second run re-tried them
        assert first["failed"] == 6 and len(db.query(
            "SELECT 1 FROM execution_orders WHERE execution_id = ? AND status = 'failed'", (first["execution_id"],))) == 6
        assert all(rows == [] for rows in db.run_checks().values())


def test_interrupt_and_resume_reach_the_same_result(env):
    assert cli(env, "run", str(ORDERS), "--quiet", "--simulate-interrupt-after", "50") == 3
    ex = latest(env)
    assert ex["status"] == "interrupted"
    assert cli(env, "resume", ex["execution_id"], "--quiet") == 0
    with Database(env["db"]) as db:
        done = db.get_execution(ex["execution_id"])
        actual = actual_outcomes(db, ex["execution_id"])
        replayed = db.query("SELECT order_id FROM orders WHERE api_duplicate = 1")
        checks = db.run_checks()
    assert (done["status"], done["succeeded"], done["failed"], done["rejected"]) == ("completed", 144, 6, 45)
    exp = expected_outcomes()
    # same final status and codes for every row; the order caught by the crash needed one extra call
    assert {r: a[:2] for r, a in actual.items()} == {r: e[:2] for r, e in exp.items()}
    assert len(replayed) >= 1
    assert all(rows == [] for rows in checks.values())


def test_validate_command_does_not_write_to_the_database(env, capsys):
    assert cli(env, "validate", str(ORDERS)) == 0
    assert "195 records, 150 valid, 45 rejected" in capsys.readouterr().out
    assert cli(env, "validate", str(ORDERS), "--strict") == 1
    assert not env["db"].exists()


def test_summary_history_export_and_check_db_commands(env, tmp_path, capsys):
    cli(env, "run", str(ORDERS), "--quiet")
    capsys.readouterr()
    assert cli(env, "summary") == 0 and "Workflow execution summary" in capsys.readouterr().out
    assert cli(env, "summary", "--json") == 0 and json.loads(capsys.readouterr().out)["totals"]["failed"] == 6
    assert cli(env, "history") == 0 and "completed" in capsys.readouterr().out
    assert cli(env, "export", "--format", "csv", "--out", str(tmp_path / "x")) == 0
    assert (tmp_path / "x" / "rejected_records.csv").exists() and not (tmp_path / "x" / "errors.json").exists()
    assert cli(env, "check-db") == 0 and "13/13 integrity checks passed" in capsys.readouterr().out


def test_fail_on_errors_exit_code(env):
    assert cli(env, "run", str(ORDERS), "--quiet", "--fail-on-errors") == 1


@pytest.mark.parametrize("name,code", [("malformed.json", 2), ("missing_columns.csv", 2), ("empty.csv", 0)])
def test_edge_case_files_through_the_cli(env, name, code):
    assert cli(env, "run", str(ROOT / "data" / "input" / "edge_cases" / name), "--quiet") == code


def test_json_sample_input(env):
    assert cli(env, "run", str(ROOT / "data" / "input" / "orders_sample.json"), "--quiet") == 0
    ex = latest(env)
    assert (ex["total_records"], ex["succeeded"], ex["rejected"]) == (12, 10, 2)


def test_resume_of_completed_run_is_refused(env, capsys):
    cli(env, "run", str(ROOT / "data" / "input" / "orders_sample.json"), "--quiet")
    assert cli(env, "resume", latest(env)["execution_id"]) == 4
    assert "E_NOT_RESUMABLE" in capsys.readouterr().err


def test_commands_without_executions(env, capsys):
    assert cli(env, "summary") == 4
    assert cli(env, "history") == 0 and "No executions" in capsys.readouterr().out


def test_cli_help_runs_as_a_module():
    out = subprocess.run([sys.executable, "-m", "src.cli", "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert out.returncode == 0
    for command in ("run", "validate", "summary", "history", "export", "resume", "check-db", "test", "mock-api"):
        assert command in out.stdout
