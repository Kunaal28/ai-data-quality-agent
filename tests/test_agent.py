import json
from types import SimpleNamespace

import pytest

from agent.dbt_runner import TestFailure, parse_test_failures
from agent.llm import Diagnoser, extract_json, offline_task_diagnosis, offline_test_diagnosis
from agent.slack import build_diagnosis_blocks


@pytest.fixture
def target_dir(tmp_path):
    run_results = {
        "results": [
            {"unique_id": "model.p.stg_orders", "status": "success"},
            {"unique_id": "test.p.unique_stg_orders_order_id.abc", "status": "fail", "failures": 1,
             "message": "Got 1 result", "compiled_code": "select order_id ...",
             "relation_name": '"w"."main_dq_failures"."unique_stg_orders_order_id"'},
            {"unique_id": "test.p.not_null_stg_customers_email.def", "status": "warn", "failures": 1},
            {"unique_id": "test.p.not_null_stg_orders_order_id.ghi", "status": "pass", "failures": 0},
        ]
    }
    manifest = {
        "nodes": {
            "model.p.stg_orders": {"name": "stg_orders", "raw_code": "select * from raw_orders"},
            "model.p.stg_customers": {"name": "stg_customers", "raw_code": "select * from raw_customers"},
            "test.p.unique_stg_orders_order_id.abc": {
                "name": "unique_stg_orders_order_id", "attached_node": "model.p.stg_orders",
                "column_name": "order_id",
                "test_metadata": {"name": "unique", "kwargs": {"column_name": "order_id", "model": "{{ ... }}"}},
            },
            "test.p.not_null_stg_customers_email.def": {
                "name": "not_null_stg_customers_email", "attached_node": "model.p.stg_customers",
                "column_name": "email", "test_metadata": {"name": "not_null", "kwargs": {}},
            },
        }
    }
    (tmp_path / "run_results.json").write_text(json.dumps(run_results))
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path


def make_failure(**overrides) -> TestFailure:
    base = dict(
        unique_id="test.p.unique_stg_orders_order_id", test_name="unique_stg_orders_order_id", status="fail",
        failures=1, message="Got 1 result", test_type="unique", model="stg_orders", column="order_id",
        test_kwargs={}, compiled_sql="select 1", model_sql="select 1", failures_relation=None, file_path=None,
    )
    base.update(overrides)
    return TestFailure(**base)


def test_parse_test_failures_returns_fail_then_warn(target_dir):
    failures = parse_test_failures(target_dir)
    assert [f.status for f in failures] == ["fail", "warn"]
    first = failures[0]
    assert first.test_type == "unique"
    assert first.model == "stg_orders"
    assert first.column == "order_id"
    assert "model" not in first.test_kwargs


def test_parse_test_failures_can_skip_warnings(target_dir):
    assert len(parse_test_failures(target_dir, include_warnings=False)) == 1


@pytest.mark.parametrize(
    "text",
    [
        '{"summary": "x", "severity": "high"}',
        '```json\n{"summary": "x", "severity": "high"}\n```',
        'Here you go:\n{"summary": "x", "severity": "high"}\nThanks',
    ],
)
def test_extract_json_handles_fences_and_prose(text):
    assert extract_json(text)["summary"] == "x"


def test_offline_diagnosis_uses_rules_and_evidence():
    d = offline_test_diagnosis(make_failure(), {"failing_rows": [{"unique_field": 1015, "n_records": 2}]})
    assert d.source == "offline-rules"
    assert "Duplicate" in d.summary
    assert "1015" in d.root_cause


def test_offline_task_diagnosis_detects_schema_drift():
    d = offline_task_diagnosis("dag", "transform", 'Binder Error: column "amount_inr" not found')
    assert "column/table that does not exist" in d.root_cause


def test_claude_response_is_parsed(monkeypatch):
    fake_text = json.dumps({
        "summary": "Order 1015 was sent twice", "root_cause": "Source re-sent the row with status COMPLETE",
        "impact": "Revenue double counted", "severity": "HIGH", "suggested_fix": "Dedup in staging",
        "fix_sql": "qualify row_number() over (partition by order_id) = 1", "confidence": 0.9,
    })
    diagnoser = Diagnoser(api_key=None, model="test-model")
    calls = {}

    def fake_create(**kwargs):
        calls.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=fake_text)])

    diagnoser.client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))
    d = diagnoser.diagnose_test_failure(make_failure(), {"failing_rows": [{"order_id": 1015}]})

    assert d.source == "claude"
    assert d.severity == "high"
    assert d.confidence == 0.9
    assert calls["model"] == "test-model"
    assert "1015" in calls["messages"][0]["content"]


def test_claude_error_falls_back_to_offline():
    diagnoser = Diagnoser(api_key=None, model="m")

    def boom(**_):
        raise RuntimeError("API down")

    diagnoser.client = SimpleNamespace(messages=SimpleNamespace(create=boom))
    assert diagnoser.diagnose_test_failure(make_failure(), {}).source == "offline-rules"


def test_slack_blocks_include_fix_sql():
    d = offline_test_diagnosis(make_failure(), {})
    d.fix_sql = "select 1"
    blocks = build_diagnosis_blocks("title", "subtitle", d)
    assert blocks[0]["type"] == "header"
    assert any("select 1" in b.get("text", {}).get("text", "") for b in blocks if b["type"] == "section")
