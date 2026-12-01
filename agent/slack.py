"""Send AI diagnostics to Slack via an incoming webhook (prints to console if not configured)."""

from __future__ import annotations

import json
import logging

import requests

from agent.llm import Diagnosis

log = logging.getLogger(__name__)

SEVERITY_EMOJI = {"critical": ":rotating_light:", "high": ":red_circle:", "medium": ":large_orange_circle:", "low": ":large_yellow_circle:"}


def _truncate(text: str, limit: int = 2900) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def build_diagnosis_blocks(title: str, subtitle: str, diagnosis: Diagnosis) -> list[dict]:
    emoji = SEVERITY_EMOJI.get(diagnosis.severity, ":warning:")
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": _truncate(f"{title}", 150)}},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"{emoji} *{diagnosis.severity.upper()}* | {subtitle}\n*{_truncate(diagnosis.summary, 500)}*",
            },
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Root cause*\n{_truncate(diagnosis.root_cause)}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Impact*\n{_truncate(diagnosis.impact)}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Suggested fix*\n{_truncate(diagnosis.suggested_fix)}"}},
    ]
    if diagnosis.fix_sql:
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": f"```{_truncate(diagnosis.fix_sql, 2800)}```"}}
        )
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"Diagnosed by {diagnosis.source} | confidence {diagnosis.confidence:.0%}",
                }
            ],
        }
    )
    blocks.append({"type": "divider"})
    return blocks


def build_summary_blocks(run_label: str, total: int, failed: int, warned: int) -> list[dict]:
    status = ":white_check_mark: All data quality checks passed" if failed == 0 and warned == 0 else (
        f":x: *{failed} failing* and *{warned} warning* data quality checks (out of {total} run)"
    )
    return [
        {"type": "header", "text": {"type": "plain_text", "text": "AI Data Quality Report"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"{status}\n_{run_label}_"}},
        {"type": "divider"},
    ]


class SlackNotifier:
    def __init__(self, webhook_url: str | None, dry_run: bool = False):
        self.webhook_url = webhook_url
        self.dry_run = dry_run or not webhook_url

    def send(self, blocks: list[dict], fallback_text: str) -> bool:
        payload = {"text": fallback_text, "blocks": blocks}
        if self.dry_run:
            log.info("Slack dry-run (no SLACK_WEBHOOK_URL set). Payload:\n%s", json.dumps(payload, indent=2)[:3000])
            return False
        try:
            resp = requests.post(self.webhook_url, json=payload, timeout=10)
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            log.error("Failed to post to Slack: %s", exc)
            return False
