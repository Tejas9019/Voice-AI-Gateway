"""
Pydantic schemas for HTTP request/response validation.
Kept separate from ORM models (SRP).
"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, field_validator, ConfigDict


# ── Auth ──────────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    username: str
    email: EmailStr
    password: str

    @field_validator("username")
    @classmethod
    def username_length(cls, v: str) -> str:
        if len(v) < 3 or len(v) > 64:
            raise ValueError("Username must be 3–64 characters")
        return v.lower()

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class TokenRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


# ── User ──────────────────────────────────────────────────────────────────────

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    is_active: bool
    created_at: datetime


# ── Session ───────────────────────────────────────────────────────────────────

class SessionSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: str
    started_at: datetime
    ended_at: Optional[datetime]
    turn_count: int
    total_stt_seconds: float
    total_llm_input_tokens: int
    total_llm_output_tokens: int
    total_tts_chars: int
    total_cost_usd: float
    avg_e2e_latency_ms: Optional[float]
    max_e2e_latency_ms: Optional[float]


# ── Turn ─────────────────────────────────────────────────────────────────────

class TurnCostBreakdown(BaseModel):
    stt_usd: float
    llm_usd: float
    tts_usd: float
    total_usd: float


# ── Metrics ───────────────────────────────────────────────────────────────────

class MetricsResponse(BaseModel):
    active_sessions: int
    circuit_breakers: dict[str, str]
    uptime_seconds: float


# ── Health ────────────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status: str
    version: str
    database: str
    redis: str
    timestamp: datetime
