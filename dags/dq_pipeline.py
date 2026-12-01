"""Daily e-commerce pipeline: load seeds -> build models -> AI data quality check.

Any task failure triggers `on_task_failure`, which sends the error to Claude for a
root-cause diagnosis and posts it to Slack. The quality_check task runs dbt tests,
diagnoses each failing test with Claude and posts a full report.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(os.getenv("DQ_PROJECT_ROOT", Path(__file__).resolve().parents[1]))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:  # Airflow 3.x
    from airflow.sdk import dag, task
except ImportError:  # Airflow 2.x
    from airflow.decorators import dag, task

from agent.airflow_callbacks import on_task_failure

default_args = {
    "owner": "data-eng",
    "retries": 0,
    "retry_delay": timedelta(minutes=2),
    "on_failure_callback": on_task_failure,
}


def _dbt(step: list[str]) -> str:
    from agent.config import get_settings
    from agent.dbt_runner import run_dbt

    settings = get_settings()
    result = run_dbt(step, settings.dbt_project_dir)
    print(result.output)
    if not result.ok:
        # The message ends up in the failure callback -> Claude diagnosis
        raise RuntimeError(f"`dbt {' '.join(step)}` failed:\n{result.tail(40)}")
    return result.tail(5)


@dag(
    dag_id="ecommerce_dq_pipeline",
    description="Ingest -> transform -> AI data quality agent",
    schedule="@daily",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,  # DuckDB allows a single writer
    default_args=default_args,
    tags=["dbt", "duckdb", "ai", "data-quality"],
)
def ecommerce_dq_pipeline():
    @task
    def ingest_raw_data() -> str:
        """Load raw CSVs into DuckDB (dbt seed stands in for an extract/load job)."""
        return _dbt(["seed", "--full-refresh"])

    @task
    def transform() -> str:
        """Build staging + mart models."""
        return _dbt(["run"])

    @task
    def ai_quality_check() -> dict:
        """Run dbt tests, diagnose failures with Claude, alert Slack."""
        from agent.quality_agent import run_quality_check

        report = run_quality_check(send_slack=True)
        summary = {"tests_run": report.tests_run, "failed": report.failed, "warned": report.warned}
        fail_on_dq = os.getenv("FAIL_DAG_ON_DQ_ERRORS", "false").lower() == "true"
        if report.has_errors and fail_on_dq:
            raise ValueError(f"Data quality checks failed: {summary}")
        return summary

    ingest_raw_data() >> transform() >> ai_quality_check()


ecommerce_dq_pipeline()
