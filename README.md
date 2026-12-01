# AI Data Quality Agent

An AI agent that monitors **Airflow** pipelines, runs **dbt** data quality tests on **DuckDB**, and uses the **Claude API** to explain root causes and suggest fixes. Diagnostics are posted to **Slack** automatically, so on-call engineers get the explanation, the evidence and a proposed fix rather than a bare "test failed" message.

**Stack:** Python · Apache Airflow · dbt · DuckDB · Claude API (Anthropic) · Slack

```mermaid
flowchart LR
    A[Airflow DAG<br/>ecommerce_dq_pipeline] --> B[ingest_raw_data<br/>dbt seed]
    B --> C[transform<br/>dbt run]
    C --> D[ai_quality_check<br/>dbt test]
    D --> E[Parse run_results.json<br/>+ manifest.json]
    E --> F[Collect evidence from DuckDB<br/>failing rows · profiles · SQL]
    F --> G[Claude API<br/>root cause · impact · fix]
    G --> H[Slack alert<br/>+ Markdown/JSON report]
    B -. task fails .-> X[on_failure_callback]
    C -. task fails .-> X
    X --> G
```

## What it does

1. **Monitors Airflow.** Every task in the DAG has an `on_failure_callback`. When a task fails (for example, a dbt model hits a schema-drift `Binder Error`), the traceback goes to Claude, and the diagnosis is posted to Slack.
2. **Runs dbt data quality tests.** Generic tests (`unique`, `not_null`, `relationships`, `accepted_values`) and a singular business-rule test run with `store_failures: true`, so the failing rows are kept in DuckDB.
3. **Gathers evidence.** For each failing test, the agent pulls the compiled test SQL, the model's source SQL, sample failing rows and a column profile.
4. **Asks Claude for a root cause.** Claude returns structured JSON: `summary`, `root_cause`, `impact`, `severity`, `suggested_fix`, `fix_sql` and `confidence`.
5. **Alerts and reports.** It sends a Slack Block Kit message and writes `reports/latest_report.md` and `reports/latest_report.json`.
6. **Degrades gracefully.** Without an API key, or if the API call fails, it falls back to rule-based diagnoses, so the pipeline never breaks because of the AI layer.

The sample data (`dbt_project/seeds/`) has planted issues for the agent to catch: a duplicate order, a null customer, an orphan customer ID, a `COMPLETE` vs `completed` status, and negative or zero amounts.

## Project structure

```
├── agent/
│   ├── config.py             # env-based settings
│   ├── dbt_runner.py         # runs dbt, parses run_results.json + manifest.json
│   ├── context.py            # pulls failing rows / profiles from DuckDB
│   ├── llm.py                # Claude prompts, JSON parsing, offline fallback
│   ├── slack.py              # Slack Block Kit alerts
│   ├── quality_agent.py      # the agent loop + report writer
│   ├── airflow_callbacks.py  # on_failure_callback for any Airflow task
│   └── main.py               # CLI
├── dags/dq_pipeline.py       # Airflow DAG (works on Airflow 2.x and 3.x)
├── dbt_project/              # dbt + DuckDB project (seeds, staging, marts, tests)
├── tests/                    # pytest unit tests (Claude API mocked)
├── docs/sample_report.md     # example output
└── .github/workflows/ci.yml  # CI: pytest + dbt parse + offline agent run
```

## Quickstart (about 5 minutes)

```bash
git clone https://github.com/<your-username>/ai-data-quality-agent.git
cd ai-data-quality-agent
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env      # add ANTHROPIC_API_KEY (and SLACK_WEBHOOK_URL if you have one)

python -m agent.main check --build --no-slack --no-fail
```

The output looks like this:

```
dbt test: 12 run, 5 failed, 2 warnings
[high] unique_stg_orders_order_id -> Order 1015 delivered twice with conflicting status values
...
Report: reports/latest_report.md
```

To post to Slack, drop `--no-slack`. To diagnose any error string, run:

```bash
python -m agent.main diagnose-task --dag ecommerce_dq_pipeline --task transform \
  --error 'Binder Error: Values list "o" does not have a column named "amount_inr"'
```

## Run it in Airflow

Airflow runs on Linux, macOS or WSL2. On Windows, use WSL.

```bash
pip install "apache-airflow==3.4.0" \
  --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-3.4.0/constraints-3.12.txt"
pip install -r requirements.txt     # after Airflow, in the same venv

export AIRFLOW_HOME=$PWD/airflow_home
export AIRFLOW__CORE__DAGS_FOLDER=$PWD/dags
export AIRFLOW__CORE__LOAD_EXAMPLES=False
# macOS only: prevents forked task processes from crashing on HTTP calls (Claude/Slack)
export OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES
export NO_PROXY="*"

airflow dags test ecommerce_dq_pipeline     # one full run from the CLI
# or the UI:
airflow standalone                          # http://localhost:8080 (login printed in the terminal)
```

Replace `3.12` in the constraint URL with your Python version.

**Demo the failure monitor:** in `dbt_project/models/marts/fct_orders.sql`, change `o.amount` to `o.amount_inr` and trigger the DAG. The `transform` task fails, and the callback sends the Binder Error to Claude and posts the diagnosis to Slack.

Set `FAIL_DAG_ON_DQ_ERRORS=true` to make the DAG go red when data quality tests fail. By default it reports and continues.

## Slack setup (2 minutes)

1. Go to https://api.slack.com/apps, then **Create New App** → **From scratch**.
2. Open **Incoming Webhooks**, turn it on, choose **Add New Webhook to Workspace**, and pick a channel.
3. Paste the URL into `.env` as `SLACK_WEBHOOK_URL`.

## Design decisions

- **Evidence over symptoms.** The LLM sees real failing rows, the compiled test SQL and the model SQL, so its root cause cites actual values (for example, "order 1015 appears twice, once as `COMPLETE`").
- **Structured output.** Claude returns strict JSON that is validated and normalised (severity enum, confidence clamped to 0 to 1). The parser tolerates code fences.
- **Never break the pipeline.** API errors fall back to deterministic rules, and the callback swallows its own exceptions.
- **Cost control.** `MAX_DIAGNOSES` caps the number of Claude calls per run, and failures are sorted so hard failures come before warnings.
- **DuckDB single-writer.** The DAG uses `max_active_runs=1`, and evidence is read with `read_only=True`.

## Tests

```bash
pytest -q
```

The unit tests cover artifact parsing, JSON extraction, the mocked Claude response, the API-failure fallback and the Slack payload. CI runs these, `dbt parse`, and an offline end-to-end agent run on every push.

## Possible extensions

- Poll the Airflow REST API (`/api/v2/dags/{dag_id}/dagRuns`) to monitor DAGs you don't own.
- Let Claude open a GitHub PR with the suggested `fix_sql`.
- Track diagnosis history in DuckDB to detect recurring issues.
