from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "claude_cli"
    llm_model: str = "haiku"
    llm_cache: bool = False
    llm_cache_dir: str = ".cache/llm"
    llm_timeout: float = 300.0

    auto_approve_threshold: float = 0.85
    ocr_min_conf: float = 0.5
    max_few_shot: int = 3
    enable_repair: bool = True

    database_url: str = "postgresql://docextract:docextract@localhost:5434/docextract"
    storage_dir: str = "./storage"
    worker_concurrency: int = 2


@lru_cache
def get_settings() -> Settings:
    return Settings()
