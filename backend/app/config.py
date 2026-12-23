"""Settings. Everything can be overridden with DOCINTEL_* variables or .env."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCINTEL_", env_file=ROOT / ".env", extra="ignore")

    # Empty means: start the bundled PostgreSQL in data/pg (see scripts/run.py).
    database_url: str = ""
    data_dir: Path = ROOT / "data"
    models_dir: Path = ROOT / "models"

    secret_key: str = ""
    session_hours: int = 12
    cookie_secure: bool = False  # set true behind HTTPS

    # rules | local | anthropic
    extractor: str = "local"
    local_model: str = "Qwen3-4B-Q4_K_M.gguf"
    anthropic_model: str = "claude-opus-5-6"

    max_upload_mb: int = 100
    max_files_per_upload: int = 50
    max_pages: int = 2000
    max_image_pixels: int = 80_000_000
    max_unzipped_mb: int = 400

    pages_per_job: int = 10
    lease_seconds: int = 300
    max_attempts: int = 3
    amount_tolerance: float = 0.01


@lru_cache
def settings() -> Settings:
    return Settings()
