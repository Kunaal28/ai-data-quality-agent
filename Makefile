.PHONY: install check check-slack test airflow clean

install:
	pip install -r requirements.txt

check:            ## seed + run + test + AI diagnosis (Slack payload printed only)
	python -m agent.main check --build --no-slack --no-fail

check-slack:      ## same, but post to SLACK_WEBHOOK_URL
	python -m agent.main check --build --no-fail

test:
	pytest -q

airflow:          ## run Airflow locally (Linux / macOS / WSL)
	AIRFLOW_HOME=$(PWD)/airflow_home AIRFLOW__CORE__DAGS_FOLDER=$(PWD)/dags \
	AIRFLOW__CORE__LOAD_EXAMPLES=False OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES NO_PROXY="*" \
	airflow standalone

clean:
	rm -rf dbt_project/target data/*.duckdb reports
