"""Airflow on_failure_callback: diagnose any failed task with Claude and alert Slack."""

from __future__ import annotations

import logging
import traceback

log = logging.getLogger(__name__)


def on_task_failure(context: dict) -> None:
    """Attach via default_args={"on_failure_callback": on_task_failure}."""
    from agent.quality_agent import diagnose_task_failure

    ti = context.get("task_instance") or context.get("ti")
    dag_id = getattr(ti, "dag_id", None) or getattr(context.get("dag"), "dag_id", "unknown_dag")
    task_id = getattr(ti, "task_id", "unknown_task")
    run_id = context.get("run_id", "")

    exc = context.get("exception")
    if exc is not None:
        error = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    else:
        error = "Task failed without an exception object (check Airflow logs)."

    try:
        diagnosis = diagnose_task_failure(dag_id, task_id, error, log_tail=str(exc or ""), run_id=run_id)
        log.info("AI diagnosis for %s.%s: %s", dag_id, task_id, diagnosis.summary)
    except Exception:  # never let alerting crash the scheduler callback
        log.exception("AI diagnosis callback failed")
