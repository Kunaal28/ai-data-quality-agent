"""CLI entry point.

Examples:
    python -m agent.main check --build          # seed + run + test + diagnose + alert
    python -m agent.main check --no-slack       # just test + diagnose, print Slack payload
    python -m agent.main diagnose-task --dag d --task t --error "Binder Error: ..."
"""

from __future__ import annotations

import argparse
import logging
import sys

from agent.config import get_settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dq-agent", description="AI Data Quality Agent")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Run dbt tests and diagnose failures")
    check.add_argument("--build", action="store_true", help="Run dbt seed + run before testing")
    check.add_argument("--select", help="dbt --select expression")
    check.add_argument("--no-slack", action="store_true", help="Print Slack payload instead of sending")
    check.add_argument("--no-fail", action="store_true", help="Exit 0 even if tests fail")

    task = sub.add_parser("diagnose-task", help="Diagnose an arbitrary pipeline/task error")
    task.add_argument("--dag", required=True)
    task.add_argument("--task", required=True)
    task.add_argument("--error", required=True)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    settings = get_settings()
    if not settings.llm_enabled:
        logging.warning("ANTHROPIC_API_KEY not set - using offline rule-based diagnoses.")

    if args.command == "check":
        from agent.quality_agent import run_quality_check

        report = run_quality_check(settings, build_first=args.build, send_slack=not args.no_slack, select=args.select)
        print(f"\nTests: {report.tests_run} | failed: {report.failed} | warnings: {report.warned}")
        print(f"Report: {settings.reports_dir / 'latest_report.md'}")
        return 1 if report.has_errors and not args.no_fail else 0

    if args.command == "diagnose-task":
        from agent.quality_agent import diagnose_task_failure

        d = diagnose_task_failure(args.dag, args.task, args.error, settings=settings)
        print(f"[{d.severity}] {d.summary}\nRoot cause: {d.root_cause}\nFix: {d.suggested_fix}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
