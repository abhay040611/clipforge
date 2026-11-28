"""ClipForge AI database schema (PostgreSQL 16).

Design rules:
- Every user-owned row carries owner/user_id so queries can always be scoped to the caller (tenant isolation).
- Status / kind columns are text + CHECK constraints (readable, migration-friendly, no PG enum type churn).
- Secrets (session tokens, email/reset tokens) are stored only as SHA-256 hashes. No card data anywhere.
- credit_ledger, payment_events and audit_logs are append-only.
- Money is integer minor units (paise / cents) + ISO currency code.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer,
                        MetaData, Numeric, String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import INET, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))


def created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


def fk(target: str, ondelete: str = "CASCADE", nullable: bool = False, index: bool = True) -> Mapped:
    return mapped_column(UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)


ROLES = ("user", "support", "admin")
USER_STATUS = ("active", "suspended", "deleted")
JOB_STATUS = ("queued", "running", "succeeded", "failed", "cancelled")
JOB_KINDS = ("ingest", "analyze", "moments", "edit", "render", "export")
ASSET_KINDS = ("source", "proxy", "audio", "broll", "music", "logo", "render", "thumbnail", "artifact")
LEDGER_KINDS = ("grant", "hold", "capture", "release", "refund", "admin_adjust", "expire")
PROVIDERS = ("razorpay", "stripe")


# ---------------------------------------------------------------- identity
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(Text)  # argon2id; NULL for OAuth-only accounts
    display_name: Mapped[str | None] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16), nullable=False, server_default="user")
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="active")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="role"),
        CheckConstraint(_in("status", USER_STATUS), name="status"),
        Index("uq_users_email_lower", func.lower(text("email")), unique=True),
    )


class OAuthAccount(Base):
    __tablename__ = "oauth_accounts"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_subject: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("provider", "provider_subject", name="uq_oauth_provider_subject"),)


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = created()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(INET)
    user_agent: Mapped[str | None] = mapped_column(String(512))


class AuthToken(Base):
    __tablename__ = "auth_tokens"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created()
    __table_args__ = (CheckConstraint(_in("purpose", ("verify_email", "reset_password")), name="purpose"),)


# ---------------------------------------------------------------- content
class Project(Base):
    __tablename__ = "projects"
    id: Mapped[uuid.UUID] = pk()
    owner_id: Mapped[uuid.UUID] = fk("users.id")
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = created()
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MediaAsset(Base):
    __tablename__ = "media_assets"
    id: Mapped[uuid.UUID] = pk()
    owner_id: Mapped[uuid.UUID] = fk("users.id")
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)  # UUID-based, never a user filename
    original_filename: Mapped[str | None] = mapped_column(String(255))  # display only
    content_type: Mapped[str | None] = mapped_column(String(100))
    sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    bytes: Mapped[int | None] = mapped_column(BigInteger)
    duration_s: Mapped[float | None] = mapped_column(Float)
    probe: Mapped[dict | None] = mapped_column(JSONB)
    license: Mapped[str | None] = mapped_column(String(64))  # for b-roll/music: user_upload, stock:<provider>, generated
    upload_status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="pending")
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(_in("kind", ASSET_KINDS), name="kind"),
        CheckConstraint(_in("upload_status", ("pending", "uploaded", "validated", "rejected")), name="upload_status"),
        CheckConstraint("bytes IS NULL OR bytes >= 0", name="bytes_nonneg"),
    )


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    project_id: Mapped[uuid.UUID | None] = fk("projects.id", nullable=True)
    source_asset_id: Mapped[uuid.UUID | None] = fk("media_assets.id", ondelete="SET NULL", nullable=True)
    parent_job_id: Mapped[uuid.UUID | None] = fk("jobs.id", ondelete="SET NULL", nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    stage: Mapped[str | None] = mapped_column(String(32))
    progress: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    result: Mapped[dict | None] = mapped_column(JSONB)  # outputs: transcript key, rendered asset ids, QC
    credits_held: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="3")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(Text)
    queue_task_id: Mapped[str | None] = mapped_column(String(255))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[datetime] = created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(_in("status", JOB_STATUS), name="status"),
        CheckConstraint(_in("kind", JOB_KINDS), name="kind"),
        CheckConstraint("progress >= 0 AND progress <= 1", name="progress_range"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts + 1", name="attempts_range"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_jobs_user_idempotency"),
        Index("ix_jobs_user_status", "user_id", "status"),
    )


class JobEvent(Base):
    __tablename__ = "job_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID] = fk("jobs.id")
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    progress: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created()


class Transcript(Base):
    __tablename__ = "transcripts"
    id: Mapped[uuid.UUID] = pk()
    asset_id: Mapped[uuid.UUID] = fk("media_assets.id")
    languages: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(512), nullable=False)  # word-level JSON lives in object storage
    word_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created()


class ClipCandidate(Base):
    __tablename__ = "clip_candidates"
    id: Mapped[uuid.UUID] = pk()
    job_id: Mapped[uuid.UUID] = fk("jobs.id")
    user_id: Mapped[uuid.UUID] = fk("users.id")
    start_s: Mapped[float] = mapped_column(Float, nullable=False)
    end_s: Mapped[float] = mapped_column(Float, nullable=False)
    category: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str | None] = mapped_column(String(200))
    scores: Mapped[dict] = mapped_column(JSONB, nullable=False)  # 10 dims: {value, rationale, evidence}
    total_score: Mapped[float | None] = mapped_column(Float)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    hooks: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    details: Mapped[dict | None] = mapped_column(JSONB)  # why, refinements, transcript, sentence span, rejected hooks
    rank: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint("end_s > start_s AND start_s >= 0", name="span"),
        CheckConstraint(_in("method", ("llm", "heuristic")), name="method"),
    )


class Clip(Base):
    __tablename__ = "clips"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    project_id: Mapped[uuid.UUID] = fk("projects.id")
    candidate_id: Mapped[uuid.UUID | None] = fk("clip_candidates.id", ondelete="SET NULL", nullable=True)
    title: Mapped[str | None] = mapped_column(String(200))
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = created()


class ClipVersion(Base):
    __tablename__ = "clip_versions"
    id: Mapped[uuid.UUID] = pk()
    clip_id: Mapped[uuid.UUID] = fk("clips.id")
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    edl: Mapped[dict] = mapped_column(JSONB, nullable=False)
    author: Mapped[str] = mapped_column(String(8), nullable=False)
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        UniqueConstraint("clip_id", "version", name="uq_clip_versions_clip_version"),
        CheckConstraint(_in("author", ("ai", "user")), name="author"),
        CheckConstraint("version >= 1", name="version_pos"),
    )


class Export(Base):
    __tablename__ = "exports"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    clip_version_id: Mapped[uuid.UUID] = fk("clip_versions.id")
    job_id: Mapped[uuid.UUID | None] = fk("jobs.id", ondelete="SET NULL", nullable=True)
    resolution: Mapped[str] = mapped_column(String(16), nullable=False)
    aspect: Mapped[str] = mapped_column(String(8), nullable=False)
    format: Mapped[str] = mapped_column(String(8), nullable=False, server_default="mp4")
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued")
    asset_id: Mapped[uuid.UUID | None] = fk("media_assets.id", ondelete="SET NULL", nullable=True)
    qc: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created()
    __table_args__ = (CheckConstraint(_in("status", JOB_STATUS), name="status"),
                      CheckConstraint(_in("aspect", ("9:16", "1:1", "16:9", "4:5")), name="aspect"))


class BrandKit(Base):
    __tablename__ = "brand_kits"
    id: Mapped[uuid.UUID] = pk()
    owner_id: Mapped[uuid.UUID] = fk("users.id")
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    logo_asset_id: Mapped[uuid.UUID | None] = fk("media_assets.id", ondelete="SET NULL", nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- billing
class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[uuid.UUID] = pk()
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)  # free, starter, pro, business
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    monthly_credits: Mapped[int] = mapped_column(Integer, nullable=False)
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False)  # max_source_minutes, max_resolution, storage_gb, concurrency
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    __table_args__ = (CheckConstraint("monthly_credits >= 0", name="credits_nonneg"),)


class Price(Base):
    __tablename__ = "prices"
    id: Mapped[uuid.UUID] = pk()
    plan_id: Mapped[uuid.UUID] = fk("plans.id")
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    interval: Mapped[str] = mapped_column(String(8), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider_price_id: Mapped[str | None] = mapped_column(String(255))  # Razorpay plan_id / Stripe price_id
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    __table_args__ = (
        CheckConstraint(_in("provider", PROVIDERS), name="provider"),
        CheckConstraint(_in("interval", ("month", "year")), name="interval"),
        CheckConstraint("amount_minor >= 0", name="amount_nonneg"),
        UniqueConstraint("plan_id", "provider", "interval", "currency", name="uq_prices_plan_provider_interval_currency"),
    )


class Subscription(Base):
    __tablename__ = "subscriptions"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="RESTRICT")
    plan_id: Mapped[uuid.UUID] = fk("plans.id", ondelete="RESTRICT")
    price_id: Mapped[uuid.UUID | None] = fk("prices.id", ondelete="RESTRICT", nullable=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_subscription_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_customer_id: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    created_at: Mapped[datetime] = created()
    updated_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(_in("provider", PROVIDERS), name="provider"),
        CheckConstraint(_in("status", ("pending", "active", "past_due", "halted", "cancelled", "expired")), name="status"),
        UniqueConstraint("provider", "provider_subscription_id", name="uq_subscriptions_provider_sub"),
        # at most one live subscription per user
        Index("uq_subscriptions_one_live_per_user", "user_id", unique=True,
              postgresql_where=text("status IN ('pending','active','past_due')")),
    )


class Payment(Base):
    __tablename__ = "payments"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="RESTRICT")
    subscription_id: Mapped[uuid.UUID | None] = fk("subscriptions.id", ondelete="SET NULL", nullable=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_payment_id: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_order_id: Mapped[str | None] = mapped_column(String(255))
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # set only after server-side verification
    credits_granted: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")  # for refund clawback
    created_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint(_in("provider", PROVIDERS), name="provider"),
        CheckConstraint(_in("status", ("created", "authorized", "captured", "failed", "refunded", "partially_refunded")), name="status"),
        CheckConstraint("amount_minor >= 0", name="amount_nonneg"),
        UniqueConstraint("provider", "provider_payment_id", name="uq_payments_provider_payment"),
    )


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[uuid.UUID] = pk()
    payment_id: Mapped[uuid.UUID] = fk("payments.id", ondelete="RESTRICT")
    provider_refund_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = created()
    __table_args__ = (CheckConstraint("amount_minor > 0", name="amount_pos"),)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="RESTRICT")
    payment_id: Mapped[uuid.UUID | None] = fk("payments.id", ondelete="SET NULL", nullable=True)
    number: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tax_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    billing_details: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    storage_key: Mapped[str | None] = mapped_column(String(512))  # generated PDF
    issued_at: Mapped[datetime] = created()


class PaymentEvent(Base):
    """Every webhook delivery. UNIQUE(provider, provider_event_id) makes processing idempotent."""
    __tablename__ = "payment_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = created()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    process_error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        CheckConstraint(_in("provider", PROVIDERS), name="provider"),
        UniqueConstraint("provider", "provider_event_id", name="uq_payment_events_provider_event"),
    )


# ---------------------------------------------------------------- credits & usage
class CreditAccount(Base):
    """One row per user; the row that gets locked (SELECT ... FOR UPDATE) for every ledger write."""
    __tablename__ = "credit_accounts"
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               primary_key=True)
    balance: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    held: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = created()
    __table_args__ = (
        CheckConstraint("held >= 0", name="held_nonneg"),
        CheckConstraint("balance >= held", name="balance_covers_holds"),  # DB-level guard against overspending
    )


class CreditLedger(Base):
    __tablename__ = "credit_ledger"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[uuid.UUID] = fk("users.id", ondelete="RESTRICT")  # history outlives hard deletes
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    held_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    job_id: Mapped[uuid.UUID | None] = fk("jobs.id", ondelete="SET NULL", nullable=True)
    payment_id: Mapped[uuid.UUID | None] = fk("payments.id", ondelete="SET NULL", nullable=True)
    actor_id: Mapped[uuid.UUID | None] = fk("users.id", ondelete="SET NULL", nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True)
    note: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = created()
    __table_args__ = (CheckConstraint(_in("kind", LEDGER_KINDS), name="kind"),)


class UsageRecord(Base):
    __tablename__ = "usage_records"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = fk("users.id")
    job_id: Mapped[uuid.UUID] = fk("jobs.id")
    source_seconds: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    processing_seconds: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    gpu_seconds: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    clips_generated: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    export_resolution: Mapped[str | None] = mapped_column(String(16))
    storage_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    ai_cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    credits_charged: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = created()
    __table_args__ = (UniqueConstraint("job_id", name="uq_usage_records_job"),)


class AIProviderCall(Base):
    __tablename__ = "ai_provider_calls"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[uuid.UUID | None] = fk("jobs.id", ondelete="SET NULL", nullable=True)
    user_id: Mapped[uuid.UUID | None] = fk("users.id", ondelete="SET NULL", nullable=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Numeric(12, 6), nullable=False, server_default="0")
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = created()


# ---------------------------------------------------------------- admin & audit
class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    rules: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # e.g. plans, user ids
    updated_at: Mapped[datetime] = created()


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    actor_id: Mapped[uuid.UUID | None] = fk("users.id", ondelete="SET NULL", nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(INET)
    meta: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = created()
