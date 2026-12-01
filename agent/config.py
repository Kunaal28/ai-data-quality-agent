"""Central configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Settings:
    project_root: Path = PROJECT_ROOT
    dbt_project_dir: Path = field(
        default_factory=lambda: Path(os.getenv("DBT_PROJECT_DIR", PROJECT_ROOT / "dbt_project"))
    )
    duckdb_path: Path = field(
        default_factory=lambda: Path(os.getenv("DUCKDB_PATH", PROJECT_ROOT / "data" / "warehouse.duckdb"))
    )
    reports_dir: Path = field(
        default_factory=lambda: Path(os.getenv("REPORTS_DIR", PROJECT_ROOT / "reports"))
    )

    anthropic_api_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    max_diagnoses: int = field(default_factory=lambda: int(os.getenv("MAX_DIAGNOSES", "10")))
    sample_rows: int = field(default_factory=lambda: int(os.getenv("SAMPLE_ROWS", "5")))

    slack_webhook_url: str | None = field(default_factory=lambda: os.getenv("SLACK_WEBHOOK_URL"))

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    @property
    def slack_enabled(self) -> bool:
        return bool(self.slack_webhook_url)


def get_settings() -> Settings:
    settings = Settings()
    # dbt's profiles.yml reads DUCKDB_PATH too, so keep both sides pointing at the same file.
    os.environ.setdefault("DUCKDB_PATH", str(settings.duckdb_path))
    settings.duckdb_path.parent.mkdir(parents=True, exist_ok=True)
    return settings
