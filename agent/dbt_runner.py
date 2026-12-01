"""Run dbt commands and turn run_results.json + manifest.json into structured test failures."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass
class DbtCommandResult:
    command: str
    returncode: int
    output: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def tail(self, lines: int = 60) -> str:
        return "\n".join(self.output.strip().splitlines()[-lines:])


@dataclass
class TestFailure:
    __test__ = False  # stop pytest from collecting this as a test class

    unique_id: str
    test_name: str
    status: str  # "fail" | "warn" | "error"
    failures: int | None
    message: str | None
    test_type: str  # unique, not_null, relationships, accepted_values, singular...
    model: str | None
    column: str | None
    test_kwargs: dict
    compiled_sql: str | None
    model_sql: str | None
    failures_relation: str | None
    file_path: str | None

    def to_dict(self) -> dict:
        return asdict(self)


def run_dbt(args: list[str], project_dir: Path, timeout: int = 900) -> DbtCommandResult:
    """Run a dbt CLI command inside the project dir and capture its output."""
    dbt_bin = Path(sys.executable).with_name("dbt")
    executable = str(dbt_bin) if dbt_bin.exists() else "dbt"
    cmd = [executable, *args, "--profiles-dir", str(project_dir), "--project-dir", str(project_dir)]
    env = {**os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false", "NO_COLOR": "1"}
    log.info("Running: %s", " ".join(cmd))
    proc = subprocess.run(
        cmd, cwd=project_dir, capture_output=True, text=True, timeout=timeout, env=env
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    return DbtCommandResult(command=" ".join(["dbt", *args]), returncode=proc.returncode, output=output)


def _load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found - did dbt run successfully?")
    return json.loads(path.read_text())


def parse_test_failures(target_dir: Path, include_warnings: bool = True) -> list[TestFailure]:
    """Read dbt artifacts and return every failing (and optionally warning) test."""
    run_results = _load_json(target_dir / "run_results.json")
    manifest = _load_json(target_dir / "manifest.json")
    nodes = manifest.get("nodes", {})

    bad_statuses = {"fail", "error"} | ({"warn"} if include_warnings else set())
    failures: list[TestFailure] = []

    for result in run_results.get("results", []):
        uid = result.get("unique_id", "")
        if not uid.startswith("test.") or result.get("status") not in bad_statuses:
            continue

        node = nodes.get(uid, {})
        meta = node.get("test_metadata") or {}
        kwargs = dict(meta.get("kwargs") or {})
        kwargs.pop("model", None)  # jinja string, not useful

        model_uid = node.get("attached_node")
        if not model_uid:
            deps = [d for d in node.get("depends_on", {}).get("nodes", []) if d.startswith(("model.", "seed."))]
            model_uid = deps[0] if deps else None
        model_node = nodes.get(model_uid, {}) if model_uid else {}

        failures.append(
            TestFailure(
                unique_id=uid,
                test_name=node.get("name", uid.split(".")[-2] if "." in uid else uid),
                status=result.get("status"),
                failures=result.get("failures"),
                message=result.get("message"),
                test_type=meta.get("name", "singular"),
                model=model_node.get("name"),
                column=node.get("column_name") or kwargs.get("column_name"),
                test_kwargs=kwargs,
                compiled_sql=result.get("compiled_code") or node.get("compiled_code"),
                model_sql=model_node.get("raw_code"),
                failures_relation=result.get("relation_name"),
                file_path=node.get("original_file_path"),
            )
        )

    # Hard failures first, then warnings
    failures.sort(key=lambda f: (f.status == "warn", f.test_name))
    return failures
