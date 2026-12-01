"""Claude-powered root-cause analysis, with an offline rule-based fallback."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass

from agent.dbt_runner import TestFailure

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a senior analytics engineer on call for a data platform built on \
Airflow, dbt and DuckDB. You receive a failing data quality test or a failed pipeline task, \
together with evidence (compiled SQL, model SQL, sample failing rows, logs).

Diagnose the most likely ROOT CAUSE (not just the symptom), judge the business impact, and \
propose a concrete fix. Be specific: reference actual values from the evidence. Prefer fixes \
at the source or staging layer over silently filtering data.

Respond with ONLY a JSON object, no markdown fences, using exactly these keys:
{
  "summary": "one-line headline of what is wrong",
  "root_cause": "2-4 sentences explaining why it happened, citing evidence",
  "impact": "who/what downstream is affected",
  "severity": "critical | high | medium | low",
  "suggested_fix": "concrete steps to fix it",
  "fix_sql": "optional SQL or dbt YAML snippet that implements the fix, or empty string",
  "confidence": 0.0
}"""


@dataclass
class Diagnosis:
    summary: str
    root_cause: str
    impact: str
    severity: str
    suggested_fix: str
    fix_sql: str = ""
    confidence: float = 0.0
    source: str = "claude"  # "claude" or "offline-rules"

    def to_dict(self) -> dict:
        return asdict(self)


def _json_default(o):
    return str(o)


def extract_json(text: str) -> dict:
    """Parse a JSON object from model output, tolerating code fences or leading prose."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end != -1:
            text = text[start : end + 1]
    return json.loads(text)


def _to_diagnosis(data: dict, source: str) -> Diagnosis:
    try:
        confidence = float(data.get("confidence", 0) or 0)
    except (TypeError, ValueError):
        confidence = 0.0
    severity = str(data.get("severity", "medium")).lower()
    if severity not in {"critical", "high", "medium", "low"}:
        severity = "medium"
    return Diagnosis(
        summary=str(data.get("summary", "")).strip(),
        root_cause=str(data.get("root_cause", "")).strip(),
        impact=str(data.get("impact", "")).strip(),
        severity=severity,
        suggested_fix=str(data.get("suggested_fix", "")).strip(),
        fix_sql=str(data.get("fix_sql", "") or "").strip(),
        confidence=max(0.0, min(confidence, 1.0)),
        source=source,
    )


class Diagnoser:
    def __init__(self, api_key: str | None, model: str, max_tokens: int = 1200):
        self.model = model
        self.max_tokens = max_tokens
        self.client = None
        if api_key:
            import anthropic

            self.client = anthropic.Anthropic(api_key=api_key)

    # ---------- public API ----------
    def diagnose_test_failure(self, failure: TestFailure, context: dict) -> Diagnosis:
        prompt = build_test_prompt(failure, context)
        if self.client is None:
            return offline_test_diagnosis(failure, context)
        return self._ask(prompt, fallback=lambda: offline_test_diagnosis(failure, context))

    def diagnose_task_failure(self, dag_id: str, task_id: str, error: str, log_tail: str = "") -> Diagnosis:
        prompt = build_task_prompt(dag_id, task_id, error, log_tail)
        if self.client is None:
            return offline_task_diagnosis(dag_id, task_id, error)
        return self._ask(prompt, fallback=lambda: offline_task_diagnosis(dag_id, task_id, error))

    # ---------- internals ----------
    def _ask(self, prompt: str, fallback) -> Diagnosis:
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
            )
            text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
            return _to_diagnosis(extract_json(text), source="claude")
        except Exception as exc:
            log.error("Claude diagnosis failed (%s) - falling back to offline rules", exc)
            return fallback()


# ---------- prompt builders ----------
def build_test_prompt(failure: TestFailure, context: dict) -> str:
    parts = [
        "A dbt data quality test failed.",
        f"Test: {failure.test_name} (type: {failure.test_type}, status: {failure.status})",
        f"Model: {failure.model}  Column: {failure.column}",
        f"Test arguments: {json.dumps(failure.test_kwargs, default=_json_default)}",
        f"dbt message: {failure.message}  Failing rows: {failure.failures}",
        f"\nCompiled test SQL:\n{failure.compiled_sql or 'n/a'}",
        f"\nModel SQL (dbt source code):\n{failure.model_sql or 'n/a'}",
        "\nSample failing rows returned by the test:\n"
        + json.dumps(context.get("failing_rows", []), indent=2, default=_json_default),
        "\nModel profile:\n" + json.dumps(context.get("model_profile", {}), indent=2, default=_json_default),
    ]
    return "\n".join(parts)


def build_task_prompt(dag_id: str, task_id: str, error: str, log_tail: str) -> str:
    return (
        "An Airflow task failed.\n"
        f"DAG: {dag_id}\nTask: {task_id}\n"
        f"Exception:\n{error[-4000:]}\n\n"
        f"Last log lines:\n{log_tail[-6000:] or 'n/a'}"
    )


# ---------- offline fallback (no API key / API error) ----------
_RULES = {
    "unique": (
        "Duplicate keys in {model}.{column}",
        "The source delivered more than one row for the same {column}. Typical causes are "
        "re-sent/late-arriving records, a missing dedup step, or a fan-out join.",
        "Deduplicate in staging with row_number() over (partition by {column} order by <loaded_at> desc) "
        "and keep rn = 1; raise the duplicate with the source owner.",
        "high",
    ),
    "not_null": (
        "Null values in {model}.{column}",
        "Rows arrived without a value for {column}. Usually an upstream extraction or mapping "
        "issue, or a column that is optional in the source but required downstream.",
        "Trace the rows back to the source extract, fix the mapping, and quarantine null rows "
        "instead of loading them into marts.",
        "high",
    ),
    "relationships": (
        "Orphan foreign keys in {model}.{column}",
        "Some {column} values have no matching parent record. Either the parent table loaded "
        "late/partially, or the child contains invalid IDs.",
        "Check load order (load parents first), backfill missing parent rows, and route orphans "
        "to a quarantine table.",
        "medium",
    ),
    "accepted_values": (
        "Unexpected values in {model}.{column}",
        "The source started sending values outside the agreed domain (e.g. different casing or "
        "a new status code).",
        "Normalize values in staging (map aliases to canonical codes) and confirm any genuinely "
        "new values with the source team before adding them to accepted_values.",
        "medium",
    ),
}


def offline_test_diagnosis(failure: TestFailure, context: dict) -> Diagnosis:
    fmt = {"model": failure.model or "model", "column": failure.column or "column"}
    summary, cause, fix, severity = _RULES.get(
        failure.test_type,
        (
            "Custom test {test} failed",
            "A business rule encoded in a singular test returned rows.",
            "Inspect the failing rows and fix the upstream logic or data.",
            "medium",
        ),
    )
    fmt["test"] = failure.test_name
    rows = context.get("failing_rows") or []
    evidence = f" Example failing rows: {json.dumps(rows[:3], default=_json_default)}" if rows else ""
    return Diagnosis(
        summary=summary.format(**fmt),
        root_cause=cause.format(**fmt) + evidence,
        impact=f"Downstream models built on {fmt['model']} may report wrong numbers.",
        severity="low" if failure.status == "warn" else severity,
        suggested_fix=fix.format(**fmt),
        confidence=0.4,
        source="offline-rules",
    )


def offline_task_diagnosis(dag_id: str, task_id: str, error: str) -> Diagnosis:
    lowered = error.lower()
    if "binder error" in lowered or "catalog error" in lowered or "compilation error" in lowered:
        cause = "A SQL model references a column/table that does not exist (schema drift or a typo)."
        fix = "Check the model SQL against the current source schema and re-run dbt."
    elif "could not set lock" in lowered or "lock" in lowered:
        cause = "Another process holds a lock on the DuckDB file."
        fix = "Make sure only one dbt/Airflow task writes to DuckDB at a time (use a pool of size 1)."
    elif "timeout" in lowered:
        cause = "The task exceeded its execution timeout."
        fix = "Profile the slow query, add incremental logic, or raise the timeout."
    else:
        cause = "The task raised an exception; see the error excerpt."
        fix = "Inspect the task log and re-run once the underlying issue is fixed."
    return Diagnosis(
        summary=f"{dag_id}.{task_id} failed",
        root_cause=f"{cause} Error: {error.strip().splitlines()[-1][:300] if error.strip() else 'n/a'}",
        impact="Downstream tasks in this DAG run were skipped; data is stale.",
        severity="high",
        suggested_fix=fix,
        confidence=0.3,
        source="offline-rules",
    )
