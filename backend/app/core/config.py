"""Settings from environment variables only. Secrets never live in code or reach the browser."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_ROOT / "infra" / ".env", REPO_ROOT / "backend" / ".env"),
                                      env_file_encoding="utf-8", extra="ignore")

    env: str = "development"  # development | test | production

    # --- database
    postgres_user: str = "clipforge"
    postgres_password: SecretStr = SecretStr("")
    postgres_db: str = "clipforge"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 55432
    database_url: SecretStr | None = None  # overrides the parts above when set

    # --- redis (rate limits now, queue in Phase 4)
    redis_host: str = "127.0.0.1"
    redis_port: int = 56379
    redis_password: SecretStr = SecretStr("")
    rate_limit_prefix: str = "cf:rl:"

    # --- object storage (S3 API)
    s3_endpoint: str | None = None  # None -> derived from s3_port for local dev
    s3_public_endpoint: str | None = None  # address browsers use for presigned URLs (None = s3_endpoint)
    s3_port: int = 58333
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_bucket: str = "clipforge-media"
    presign_ttl_s: int = 900

    # --- web / sessions
    app_base_url: str = "http://localhost:3000"   # frontend, used in email links
    api_base_url: str = "http://localhost:8000"
    cors_origins: list[str] = ["http://localhost:3000"]
    cookie_secure: bool = False  # MUST be true in production (HTTPS)
    # --- monitoring (Phase 12)
    metrics_token: SecretStr = SecretStr("")  # if set, GET /metrics needs "Authorization: Bearer <token>"
    sentry_dsn: SecretStr = SecretStr("")     # Sentry-protocol error reporting (Sentry, GlitchTip); empty = off
    release: str = ""                         # version tag reported with errors (set by the image build)
    session_ttl_days: int = 14

    # --- auth policy
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    verify_token_ttl_hours: int = 48
    reset_token_ttl_minutes: int = 30

    # --- uploads
    max_upload_bytes: int = 20 * 1024 ** 3   # 20 GB hard ceiling; plans set lower limits in Phase 9
    max_source_seconds: int = 4 * 3600

    # --- jobs / workers
    queue_mode: str = "celery"         # "celery" (real workers) | "manual" (tests call run_job themselves)
    broker_db: int = 1                 # Redis database used as the Celery broker
    worker_scratch: str = str(REPO_ROOT / "work" / "saas")  # per-job temp dirs, deleted after each job
    whisper_model: str = "auto"        # auto = large-v3-turbo on GPU, small on CPU
    transcribe_chunk_s: float = 600.0
    transcribe_parallel: int = 1      # chunks transcribed at once on a GPU (measured: 2 = only ~2% faster here)
    max_clips_per_job: int = 20
    video_encoder: str = "auto"       # auto (NVENC when the GPU can open a session, else x264) | x264 | nvenc
    source_cache_gb: float = 0.0      # worker-local cache of downloaded sources (0 = off)
    source_cache_ttl_h: float = 6.0   # cached sources unused this long are removed
    source_cache_dir: str = str(REPO_ROOT / "work" / "source-cache")
    free_signup_credits: int = 30      # granted once, on email verification

    # --- AI moment detection ("none" = heuristic only; anthropic needs ANTHROPIC_API_KEY in the environment)
    llm_provider: str = "anthropic"
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "high"
    anthropic_api_key: SecretStr = SecretStr("")  # read from ANTHROPIC_API_KEY / backend/.env, never logged

    # --- billing (all secrets from the environment; a provider without keys is simply "not configured")
    razorpay_key_id: str | None = None
    razorpay_key_secret: SecretStr = SecretStr("")
    razorpay_webhook_secret: SecretStr = SecretStr("")
    stripe_secret_key: SecretStr = SecretStr("")
    stripe_webhook_secret: SecretStr = SecretStr("")
    invoice_seller: dict = {"name": "ClipForge AI", "address": "", "tax_id": ""}  # set your legal details

    # --- email: "console" (dev: logs the email), "memory" (tests) or "smtp"
    mail_backend: str = "console"
    mail_from: str = "ClipForge AI <no-reply@clipforge.local>"
    mail_dir: str = str(REPO_ROOT / "work" / "mail")  # file backend (dev / e2e tests)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr = SecretStr("")
    smtp_ca_file: str | None = None  # extra CA bundle for the SMTP server's certificate (private CA)

    # --- Google OAuth (disabled unless both are set)
    google_client_id: str | None = None
    google_client_secret: SecretStr = SecretStr("")

    def sqlalchemy_url(self, db: str | None = None) -> str:
        if self.database_url and db is None:
            return self.database_url.get_secret_value()
        return (f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password.get_secret_value()}"
                f"@{self.postgres_host}:{self.postgres_port}/{db or self.postgres_db}")

    @property
    def broker_url(self) -> str:
        pw = self.redis_password.get_secret_value()
        return f"redis://{':' + pw + '@' if pw else ''}{self.redis_host}:{self.redis_port}/{self.broker_db}"

    @property
    def s3_url(self) -> str:
        return self.s3_endpoint or f"http://127.0.0.1:{self.s3_port}"

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
