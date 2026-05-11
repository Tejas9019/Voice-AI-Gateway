"""
ORM models – all tables live here.

Naming conventions:
  - Tables: snake_case plural
  - Columns: snake_case
  - PKs: always `id` (BigInteger auto-increment)
"""

from datetime import datetime, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ── Users ─────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False)

    sessions = relationship("Session", back_populates="user", lazy="dynamic")
    usage_records = relationship("UsageRecord", back_populates="user", lazy="dynamic")

    __table_args__ = (
        Index("ix_users_email", "email"),
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} username={self.username!r}>"


# ── Sessions ──────────────────────────────────────────────────────────────────

class Session(Base):
    __tablename__ = "sessions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    session_id = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    started_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    termination_reason = Column(String(64), nullable=True)  # normal|error|rate_limited|timeout
    client_ip = Column(String(45), nullable=True)
    user_agent = Column(String(512), nullable=True)

    # Aggregate usage counters (updated in real-time)
    total_stt_seconds = Column(Float, default=0.0, nullable=False)
    total_llm_input_tokens = Column(Integer, default=0, nullable=False)
    total_llm_output_tokens = Column(Integer, default=0, nullable=False)
    total_tts_chars = Column(Integer, default=0, nullable=False)
    total_cost_usd = Column(Float, default=0.0, nullable=False)

    # E2E latency stats
    avg_e2e_latency_ms = Column(Float, nullable=True)
    max_e2e_latency_ms = Column(Float, nullable=True)
    turn_count = Column(Integer, default=0, nullable=False)

    user = relationship("User", back_populates="sessions")
    turns = relationship("TurnRecord", back_populates="session", lazy="dynamic")

    __table_args__ = (
        Index("ix_sessions_user_id", "user_id"),
        Index("ix_sessions_started_at", "started_at"),
    )

    def __repr__(self) -> str:
        return f"<Session id={self.id} session_id={self.session_id!r}>"


# ── Per-turn records ──────────────────────────────────────────────────────────

class TurnRecord(Base):
    __tablename__ = "turn_records"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    session_id = Column(BigInteger, ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    turn_index = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), default=_utcnow, nullable=False)

    # STT
    stt_seconds = Column(Float, default=0.0, nullable=False)
    transcript = Column(Text, nullable=True)

    # LLM
    llm_input_tokens = Column(Integer, default=0, nullable=False)
    llm_output_tokens = Column(Integer, default=0, nullable=False)
    llm_response_preview = Column(String(512), nullable=True)

    # TTS
    tts_chars = Column(Integer, default=0, nullable=False)

    # Latency (ms)
    e2e_latency_ms = Column(Float, nullable=True)
    stt_latency_ms = Column(Float, nullable=True)
    llm_latency_ms = Column(Float, nullable=True)
    tts_latency_ms = Column(Float, nullable=True)

    # Cost
    cost_stt_usd = Column(Float, default=0.0, nullable=False)
    cost_llm_usd = Column(Float, default=0.0, nullable=False)
    cost_tts_usd = Column(Float, default=0.0, nullable=False)
    cost_total_usd = Column(Float, default=0.0, nullable=False)

    session = relationship("Session", back_populates="turns")

    __table_args__ = (
        Index("ix_turns_session_id", "session_id"),
    )


# ── Daily usage records (for quota enforcement) ───────────────────────────────

class UsageRecord(Base):
    __tablename__ = "usage_records"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    date = Column(String(10), nullable=False)  # YYYY-MM-DD

    stt_seconds = Column(Float, default=0.0, nullable=False)
    llm_input_tokens = Column(Integer, default=0, nullable=False)
    llm_output_tokens = Column(Integer, default=0, nullable=False)
    tts_chars = Column(Integer, default=0, nullable=False)
    cost_usd = Column(Float, default=0.0, nullable=False)

    user = relationship("User", back_populates="usage_records")

    __table_args__ = (
        Index("ix_usage_user_date", "user_id", "date", unique=True),
    )
