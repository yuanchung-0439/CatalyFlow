from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CATALYFLOW_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://catalyflow:catalyflow@localhost:54329/catalyflow"
    redis_url: str = "redis://localhost:63799/0"
    ollama_url: str = "http://localhost:11434"
    data_dir: Path = Path("./data")


@lru_cache
def get_settings() -> Settings:
    return Settings()
