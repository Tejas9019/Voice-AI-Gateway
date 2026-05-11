"""
Core configuration module.
Loads and validates all environment variables using pydantic-settings.
"""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────
    app_name: str = "Voice AI Gateway"
    app_version: str = "1.0.0"
    debug: bool = False
    log_level: str = "INFO"

    # ── Security ─────────────────────────────────────────────────
    jwt_secret_key: str = "change-me-in-production-use-32-bytes-min"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60

    # ── MySQL ─────────────────────────────────────────────────────
    mysql_host: str = "mysql"
    mysql_port: int = 3306
    mysql_user: str = "voiceai"
    mysql_password: str = "voiceai_pass"
    mysql_database: str = "voiceai"
    mysql_pool_size: int = 10
    mysql_max_overflow: int = 20
    mysql_pool_timeout: int = 30
    mysql_pool_recycle: int = 3600

    @property
    def mysql_dsn(self) -> str:
        return (
            f"mysql+aiomysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
        )

    @property
    def mysql_dsn_sync(self) -> str:
        return (
            f"mysql+pymysql://{self.mysql_user}:{self.mysql_password}"
            f"@{self.mysql_host}:{self.mysql_port}/{self.mysql_database}"
        )

    # ── Redis ─────────────────────────────────────────────────────
    redis_host: str = "redis"
    redis_port: int = 6379
    redis_password: str = ""
    redis_db: int = 0
    redis_max_connections: int = 50

    @property
    def redis_url(self) -> str:
        if self.redis_password:
            return f"redis://:{self.redis_password}@{self.redis_host}:{self.redis_port}/{self.redis_db}"
        return f"redis://{self.redis_host}:{self.redis_port}/{self.redis_db}"

    # ── Rate Limiting ─────────────────────────────────────────────
    max_concurrent_calls_per_user: int = 2
    max_daily_stt_seconds: int = 3600       # 1 hour per user per day
    max_daily_llm_tokens: int = 100_000
    max_daily_tts_chars: int = 500_000
    rate_limit_window_seconds: int = 86400  # 24 h

    # ── AI Providers ──────────────────────────────────────────────
    llm_provider: str = "openai"        # openai | google
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"

    google_api_key: str = ""
    google_model: str = "gemini-1.5-flash"

    deepgram_api_key: str = ""          # STT
    cartesia_api_key: str = ""          # TTS

    # ── Circuit-Breaker ───────────────────────────────────────────
    cb_failure_threshold: int = 5       # open after N consecutive failures
    cb_recovery_timeout: int = 30       # seconds before half-open probe
    cb_half_open_max_calls: int = 1

    # ── Pipeline / Latency ───────────────────────────────────────
    pipeline_timeout_seconds: int = 30
    target_e2e_latency_ms: int = 2000

    # ── Cost estimation (USD per unit) ───────────────────────────
    cost_stt_per_second: float = 0.0001
    cost_llm_input_per_token: float = 0.00000015
    cost_llm_output_per_token: float = 0.00000060
    cost_tts_per_char: float = 0.000030

    # ── Metrics / Observability ───────────────────────────────────
    prometheus_port: int = 9090


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
