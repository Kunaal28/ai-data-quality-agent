"""Pull evidence out of DuckDB (failing rows, row counts) to give Claude real context."""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb

from agent.dbt_runner import TestFailure

log = logging.getLogger(__name__)


def _rows_as_dicts(con: duckdb.DuckDBPyConnection, sql: str) -> list[dict]:
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def fetch_failing_rows(duckdb_path: Path, failure: TestFailure, limit: int = 5) -> list[dict]:
    """Return sample rows from the dbt store_failures table for this test."""
    if not failure.failures_relation or not duckdb_path.exists():
        return []
    try:
        with duckdb.connect(str(duckdb_path), read_only=True) as con:
            return _rows_as_dicts(con, f"select * from {failure.failures_relation} limit {int(limit)}")
    except Exception as exc:  # table may not exist if the test errored
        log.warning("Could not read failing rows for %s: %s", failure.test_name, exc)
        return []


def fetch_model_profile(duckdb_path: Path, model: str | None, column: str | None) -> dict:
    """Small profile of the model under test: row count and null/distinct counts for the column."""
    if not model or not duckdb_path.exists():
        return {}
    try:
        with duckdb.connect(str(duckdb_path), read_only=True) as con:
            rel = _find_relation(con, model)
            if not rel:
                return {}
            profile = {"relation": rel, "row_count": con.execute(f"select count(*) from {rel}").fetchone()[0]}
            if column:
                nulls, distinct = con.execute(
                    f'select count(*) filter (where "{column}" is null), count(distinct "{column}") from {rel}'
                ).fetchone()
                profile.update({"column": column, "null_count": nulls, "distinct_count": distinct})
            return profile
    except Exception as exc:
        log.warning("Could not profile %s: %s", model, exc)
        return {}


def _find_relation(con: duckdb.DuckDBPyConnection, model: str) -> str | None:
    row = con.execute(
        "select table_schema, table_name from information_schema.tables "
        "where table_name = ? and table_schema not like '%dq_failures' limit 1",
        [model],
    ).fetchone()
    return f'"{row[0]}"."{row[1]}"' if row else None


def build_context(duckdb_path: Path, failure: TestFailure, sample_rows: int = 5) -> dict:
    return {
        "failing_rows": fetch_failing_rows(duckdb_path, failure, sample_rows),
        "model_profile": fetch_model_profile(duckdb_path, failure.model, failure.column),
    }
