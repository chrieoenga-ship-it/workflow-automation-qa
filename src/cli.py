"""Command-line interface.

    python -m src.cli run data/input/orders.csv
    python -m src.cli validate data/input/orders.csv
    python -m src.cli summary [--execution-id EXE-...]
    python -m src.cli history
    python -m src.cli export --execution-id EXE-... --format csv --out exports/
    python -m src.cli resume EXE-...
    python -m src.cli check-db
    python -m src.cli test [-- pytest options]
    python -m src.cli mock-api --port 8085

Run `python -m src.cli <command> --help` for the options of each command.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from .config import ROOT, load_settings
from .database import Database
from .ingestion import IngestionError, ingest
from .logging_config import close_logging, setup_logging
from .reporting import build_summary, export_reports, summary_markdown
from .validation import validate_all
from .workflow import WorkflowError, WorkflowRunner, new_execution_id

EXIT_OK, EXIT_ERRORS, EXIT_INPUT, EXIT_INTERRUPTED, EXIT_USAGE = 0, 1, 2, 3, 4


def _settings(args):
    overrides = {}
    s = load_settings(Path(args.config) if args.config else None)
    if getattr(args, "db", None):
        overrides["db_path"] = Path(args.db)
    if getattr(args, "api_url", None):
        overrides["api_url"] = args.api_url
    if getattr(args, "reports_dir", None):
        overrides["reports_dir"] = Path(args.reports_dir)
    return s.with_overrides(**overrides) if overrides else s


def _print_run(result) -> None:
    t = result.totals
    print()
    print(f"Execution {result.execution_id}: {result.status.upper()}")
    if result.stages:
        print(f"  {'stage':<22}{'in':>6}{'out':>6}{'rejected/failed':>17}")
        for st in result.stages:
            print(f"  {st.stage:<22}{st.records_in:>6}{st.records_out:>6}{st.rejected:>17}")
    print(f"  records read {t['records_read']} | succeeded {t['succeeded']} | failed {t['failed']} | "
          f"rejected {t['rejected']} | skipped {t['skipped_already_processed']} | retries {t['retries']}")
    if result.summary.get("duration_seconds") is not None:
        print(f"  duration {result.summary['duration_seconds']} s")
    if result.summary.get("error"):
        e = result.summary["error"]
        print(f"  error {e['code']}: {e['message']}")
    if result.report_dir:
        print(f"  reports written to {result.report_dir}")


def cmd_run(args) -> int:
    s = _settings(args)
    eid = new_execution_id()
    setup_logging(s.log_dir, eid, console=not args.quiet)
    try:
        with Database(s.db_path) as db:
            result = WorkflowRunner(s, db).run(args.input, interrupt_after=args.simulate_interrupt_after,
                                              execution_id=eid)
    finally:
        close_logging()
    _print_run(result)
    if result.status == "interrupted":
        print(f"  resume with: python -m src.cli resume {result.execution_id}")
        return EXIT_INTERRUPTED
    if result.status == "failed":
        return EXIT_INPUT
    if args.fail_on_errors and (result.totals["failed"] or result.totals["rejected"]):
        return EXIT_ERRORS
    return EXIT_OK


def cmd_resume(args) -> int:
    s = _settings(args)
    setup_logging(s.log_dir, args.execution_id, console=not args.quiet)
    try:
        with Database(s.db_path) as db:
            result = WorkflowRunner(s, db).resume(args.execution_id)
    except WorkflowError as exc:
        print(f"error {exc.code}: {exc.message}", file=sys.stderr)
        return EXIT_USAGE
    finally:
        close_logging()
    _print_run(result)
    return EXIT_INTERRUPTED if result.status == "interrupted" else EXIT_OK


def cmd_validate(args) -> int:
    s = _settings(args)
    try:
        ing = ingest(args.input)
    except IngestionError as exc:
        print(f"File rejected: {exc.code}: {exc.message}")
        return EXIT_INPUT
    validated = validate_all(ing.records, s.rules, s.today)
    bad = [v for v in validated if not v.is_valid]
    print(f"{args.input}: {len(validated)} records, {len(validated) - len(bad)} valid, {len(bad)} rejected")
    for v in bad[: args.limit]:
        oid = v.record.data.get("order_id")
        print(f"  row {v.record.row_number:>4} {str(oid or '-'):<12} " + "; ".join(f"{i.code} ({i.message})" for i in v.issues))
    if len(bad) > args.limit:
        print(f"  ... {len(bad) - args.limit} more (use --limit)")
    return EXIT_ERRORS if (bad and args.strict) else EXIT_OK


def _pick_execution(db: Database, eid: str | None) -> dict | None:
    return db.get_execution(eid) if eid else db.latest_execution()


def cmd_summary(args) -> int:
    s = _settings(args)
    with Database(s.db_path) as db:
        ex = _pick_execution(db, args.execution_id)
        if not ex:
            print("No executions found.", file=sys.stderr)
            return EXIT_USAGE
        summary = build_summary(db, ex["execution_id"])
    print(json.dumps(summary, indent=2) if args.json else summary_markdown(summary))
    return EXIT_OK


def cmd_history(args) -> int:
    s = _settings(args)
    with Database(s.db_path) as db:
        rows = db.list_executions()
    if not rows:
        print("No executions found.")
        return EXIT_OK
    print(f"{'execution_id':<26}{'status':<13}{'read':>6}{'ok':>6}{'failed':>8}{'rejected':>10}{'skipped':>9}"
          f"{'retries':>9}{'seconds':>9}  input")
    for r in rows:
        print(f"{r['execution_id']:<26}{r['status']:<13}{r['total_records']:>6}{r['succeeded']:>6}{r['failed']:>8}"
              f"{r['rejected']:>10}{r['skipped']:>9}{r['retries']:>9}{(r['duration_s'] or 0):>9.2f}  {r['input_file']}")
    return EXIT_OK


def cmd_export(args) -> int:
    s = _settings(args)
    formats = ("csv", "json") if args.format == "both" else (args.format,)
    with Database(s.db_path) as db:
        ex = _pick_execution(db, args.execution_id)
        if not ex:
            print("No executions found.", file=sys.stderr)
            return EXIT_USAGE
        out = Path(args.out) if args.out else s.reports_dir / ex["execution_id"]
        files = export_reports(db, ex["execution_id"], out, formats)
    print(f"Wrote {len(files)} files to {out}")
    for f in files:
        print(f"  {f.name}")
    return EXIT_OK


def cmd_check_db(args) -> int:
    s = _settings(args)
    with Database(s.db_path) as db:
        results = db.run_checks()
    failed = {k: v for k, v in results.items() if v}
    for name, rows in results.items():
        print(f"  {'FAIL' if rows else 'PASS'}  {name}" + (f" ({len(rows)} rows)" if rows else ""))
    print(f"{len(results) - len(failed)}/{len(results)} integrity checks passed")
    return EXIT_ERRORS if failed else EXIT_OK


def cmd_test(args) -> int:
    cmd = [sys.executable, "-m", "pytest", *args.pytest_args]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd, cwd=ROOT)


def cmd_mock_api(args) -> int:
    from mock_api.server import main as mock_main

    argv = ["--port", str(args.port), "--host", args.host]
    if args.scenarios:
        argv += ["--scenarios", args.scenarios]
    mock_main(argv)
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m src.cli",
                                description="Customer order workflow automation: validate, process, retry, report.")
    p.add_argument("--config", help="settings JSON file (default config/settings.json)")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp, db=True):
        if db:
            sp.add_argument("--db", help="SQLite database path (overrides settings)")
        return sp

    sp = common(sub.add_parser("run", help="run the complete workflow on an input file"))
    sp.add_argument("input", help="CSV or JSON file of orders")
    sp.add_argument("--api-url", help="order API base URL, or 'embedded' to start the local mock API")
    sp.add_argument("--reports-dir", help="folder for the generated reports")
    sp.add_argument("--fail-on-errors", action="store_true", help="exit with code 1 if any order failed or was rejected")
    sp.add_argument("--simulate-interrupt-after", type=int, metavar="N",
                    help="testing aid: stop as if the process crashed after N orders were accepted by the API")
    sp.add_argument("--quiet", action="store_true", help="no log lines on the console")
    sp.set_defaults(func=cmd_run)

    sp = common(sub.add_parser("resume", help="resume an interrupted execution"))
    sp.add_argument("execution_id")
    sp.add_argument("--api-url")
    sp.add_argument("--reports-dir")
    sp.add_argument("--quiet", action="store_true")
    sp.set_defaults(func=cmd_resume)

    sp = sub.add_parser("validate", help="check an input file without processing it (no database writes)")
    sp.add_argument("input")
    sp.add_argument("--strict", action="store_true", help="exit with code 1 if any record is rejected")
    sp.add_argument("--limit", type=int, default=50, help="maximum rejected rows to list (default 50)")
    sp.set_defaults(func=cmd_validate)

    sp = common(sub.add_parser("summary", help="show the summary of an execution (default: latest)"))
    sp.add_argument("--execution-id")
    sp.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    sp.set_defaults(func=cmd_summary)

    sp = common(sub.add_parser("history", help="list all executions"))
    sp.set_defaults(func=cmd_history)

    sp = common(sub.add_parser("export", help="export the reports of an execution (default: latest)"))
    sp.add_argument("--execution-id")
    sp.add_argument("--format", choices=["csv", "json", "both"], default="both")
    sp.add_argument("--out", help="output folder (default reports/<execution_id>)")
    sp.set_defaults(func=cmd_export)

    sp = common(sub.add_parser("check-db", help="run the SQL integrity checks in sql/validation_queries.sql"))
    sp.set_defaults(func=cmd_check_db)

    sp = sub.add_parser("test", help="run the automated test suite (extra arguments go to pytest)")
    sp.add_argument("pytest_args", nargs=argparse.REMAINDER)
    sp.set_defaults(func=cmd_test)

    sp = sub.add_parser("mock-api", help="run the mock order API in the foreground")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8085)
    sp.add_argument("--scenarios", default=str(ROOT / "data" / "input" / "api_scenarios.json"))
    sp.set_defaults(func=cmd_mock_api)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
