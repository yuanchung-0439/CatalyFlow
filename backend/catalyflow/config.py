from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CATALYFLOW_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://catalyflow:catalyflow@localhost:54329/catalyflow"
    redis_url: str = "redis://localhost:63799/0"
    ollama_url: str = "http://localhost:11434"
    data_dir: Path = Path("./data")
    templates_dir: Path = Path(__file__).resolve().parents[2] / "templates"
    worker_concurrency: int = 2
    # 安全模型等 Ollama 回應的秒數：電腦負載高時，載入模型可能超過兩分鐘
    ollama_timeout_seconds: int = 300
    max_upload_mb: int = 50
    raw_input_ttl_hours: int = 168  # 排隊中的文字輸入原文在 Redis 保留的時間
    approval_ttl_hours: int = 72  # 等待人工審核的原文在 Redis 保留的時間
    timezone: str = "Asia/Taipei"  # 排程 cron 與儀表板「今日」的時區（CATALYFLOW_TIMEZONE）

    @property
    def sync_database_url(self) -> str:
        """同步驅動（psycopg）用的連線字串，給 Alembic 與向量庫使用。"""
        return self.database_url.replace("+asyncpg", "+psycopg")


@lru_cache
def get_settings() -> Settings:
    return Settings()
