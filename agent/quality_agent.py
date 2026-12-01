"""The agent loop: run dbt tests -> gather evidence -> ask Claude -> alert Slack -> write report."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from agent.config import Settings, get_settings
from agent.context import build_context
from agent.dbt_runner import TestFailure, parse_test_failures, run_dbt
from agent.llm import Diagnoser, Diagnosis
from agent.slack import SlackNotifier, build_diagnosis_blocks, build_summary_blocks

log = logging.getLogger(__name__)


@dataclass
class QualityReport:
    run_at: str
    tests_run: int
    failed: int
    warned: int
    items: list[dict] = field(default_factory=list)
    dbt_error: str | None = None

    @property
    def has_errors(self) -> bool:
        return self.failed > 0 or self.dbt_error is not None


def _count_tests(settings: Settings) -> int:
    path = settings.dbt_project_dir / "target" / "run_results.json"
    if not path.exists():
        return 0
    results = json.loads(path.read_text()).get("results", [])
    return sum(1 for r in results if r.get("unique_id", "").startswith("test."))


def run_quality_check(
    settings: Settings | None = None,
    build_first: bool = False,
    send_slack: bool = True,
    select: str | None = None,
) -> QualityReport:
    settings = settings or get_settings()
    run_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    diagnoser = Diagnoser(settings.anthropic_api_key, settings.anthropic_model)
    notifier = SlackNotifier(settings.slack_webhook_url, dry_run=not send_slack)

    if build_first:
        for step in (["seed"], ["run"]):
            res = run_dbt(step, settings.dbt_project_dir)
            if not res.ok:
                diag = diagnoser.diagnose_task_failure("dbt_cli", f"dbt {step[0]}", res.tail(80), res.output)
                notifier.send(build_diagnosis_blocks(f"dbt {step[0]} failed", "pipeline step", diag), diag.summary)
                return _write_report(
                    settings, QualityReport(run_at, 0, 0, 0, [_item(None, diag)], dbt_error=res.tail(40))
                )

    test_args = ["test"] + (["--select", select] if select else [])
    test_result = run_dbt(test_args, settings.dbt_project_dir)
    try:
        failures = parse_test_failures(settings.dbt_project_dir / "target")
    except FileNotFoundError:
        diag = diagnoser.diagnose_task_failure("dbt_cli", "dbt test", test_result.tail(80), test_result.output)
        notifier.send(build_diagnosis_blocks("dbt test could not run", "pipeline step", diag), diag.summary)
        return _write_report(settings, QualityReport(run_at, 0, 0, 0, [_item(None, diag)], test_result.tail(40)))

    hard = [f for f in failures if f.status in ("fail", "error")]
    warns = [f for f in failures if f.status == "warn"]
    report = QualityReport(run_at=run_at, tests_run=_count_tests(settings), failed=len(hard), warned=len(warns))
    log.info("dbt test: %s run, %s failed, %s warnings", report.tests_run, report.failed, report.warned)

    blocks = build_summary_blocks(
        f"{run_at} | model: {settings.anthropic_model if settings.llm_enabled else 'offline rules'}",
        report.tests_run,
        report.failed,
        report.warned,
    )
    for failure in failures[: settings.max_diagnoses]:
        context = build_context(settings.duckdb_path, failure, settings.sample_rows)
        diagnosis = diagnoser.diagnose_test_failure(failure, context)
        log.info("[%s] %s -> %s", diagnosis.severity, failure.test_name, diagnosis.summary)
        report.items.append(_item(failure, diagnosis, context))
        blocks += build_diagnosis_blocks(
            f"{failure.test_type} test {failure.status}: {failure.model}.{failure.column or ''}".rstrip("."),
            f"`{failure.test_name}` | {failure.failures} bad row(s)",
            diagnosis,
        )

    # Slack allows 50 blocks per message
    for i in range(0, len(blocks), 50):
        notifier.send(blocks[i : i + 50], f"Data quality: {report.failed} failed, {report.warned} warnings")

    return _write_report(settings, report)


def diagnose_task_failure(
    dag_id: str, task_id: str, error: str, log_tail: str = "", settings: Settings | None = None, run_id: str = ""
) -> Diagnosis:
    """Used by the Airflow on_failure_callback for any failed task."""
    settings = settings or get_settings()
    diagnoser = Diagnoser(settings.anthropic_api_key, settings.anthropic_model)
    diagnosis = diagnoser.diagnose_task_failure(dag_id, task_id, error, log_tail)
    notifier = SlackNotifier(settings.slack_webhook_url)
    notifier.send(
        build_diagnosis_blocks(f"Airflow task failed: {dag_id}.{task_id}", f"run `{run_id}`", diagnosis),
        f"Airflow task failed: {dag_id}.{task_id} - {diagnosis.summary}",
    )
    return diagnosis


def _item(failure: TestFailure | None, diagnosis: Diagnosis, context: dict | None = None) -> dict:
    return {
        "test": failure.to_dict() if failure else None,
        "evidence": context or {},
        "diagnosis": diagnosis.to_dict(),
    }


def _write_report(settings: Settings, report: QualityReport) -> QualityReport:
    settings.reports_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_at": report.run_at,
        "tests_run": report.tests_run,
        "failed": report.failed,
        "warned": report.warned,
        "dbt_error": report.dbt_error,
        "items": report.items,
    }
    (settings.reports_dir / "latest_report.json").write_text(json.dumps(payload, indent=2, default=str))
    (settings.reports_dir / "latest_report.md").write_text(render_markdown(report))
    log.info("Report written to %s", settings.reports_dir / "latest_report.md")
    return report


def render_markdown(report: QualityReport) -> str:
    lines = [
        "# AI Data Quality Report",
        "",
        f"- **Run at:** {report.run_at}",
        f"- **Tests run:** {report.tests_run}",
        f"- **Failed:** {report.failed}",
        f"- **Warnings:** {report.warned}",
        "",
    ]
    if report.dbt_error:
        lines += ["## dbt error", "", "```", report.dbt_error, "```", ""]
    for item in report.items:
        d = item["diagnosis"]
        t = item["test"] or {}
        title = t.get("test_name", "pipeline step")
        lines += [
            f"## [{d['severity'].upper()}] {title}",
            "",
            f"**{d['summary']}**",
            "",
            f"- **Model / column:** {t.get('model')} / {t.get('column')}" if t else "",
            f"- **Bad rows:** {t.get('failures')}" if t else "",
            f"- **Diagnosed by:** {d['source']} (confidence {d['confidence']:.0%})",
            "",
            f"**Root cause:** {d['root_cause']}",
            "",
            f"**Impact:** {d['impact']}",
            "",
            f"**Suggested fix:** {d['suggested_fix']}",
            "",
        ]
        if d.get("fix_sql"):
            lines += ["```sql", d["fix_sql"], "```", ""]
    return "\n".join(line for line in lines if line is not None) + "\n"
