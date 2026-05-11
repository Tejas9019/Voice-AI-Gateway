"""
Prometheus metrics registry.

All metrics are defined here (single source of truth) and imported
by the modules that need them. This avoids duplicate-registration errors.
"""

from prometheus_client import (
    Counter,
    Gauge,
    Histogram,
    Summary,
    CollectorRegistry,
    REGISTRY,
)

# ── Connection / Session ──────────────────────────────────────────────────────

ACTIVE_SESSIONS = Gauge(
    "voiceai_active_sessions_total",
    "Number of currently active WebSocket sessions",
    ["user_id"],
)

SESSIONS_CREATED = Counter(
    "voiceai_sessions_created_total",
    "Total WebSocket sessions created",
)

SESSIONS_TERMINATED = Counter(
    "voiceai_sessions_terminated_total",
    "Total WebSocket sessions terminated",
    ["reason"],  # normal | error | rate_limited | timeout
)

# ── Latency ───────────────────────────────────────────────────────────────────

E2E_LATENCY = Histogram(
    "voiceai_e2e_latency_seconds",
    "End-to-end latency per turn (speech-in → audio-out)",
    buckets=[0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0],
)

STT_LATENCY = Histogram(
    "voiceai_stt_latency_seconds",
    "Speech-to-text transcription latency",
    buckets=[0.05, 0.1, 0.2, 0.5, 1.0, 2.0],
)

LLM_LATENCY = Histogram(
    "voiceai_llm_latency_seconds",
    "LLM inference latency (first token)",
    buckets=[0.1, 0.25, 0.5, 1.0, 2.0, 5.0],
)

TTS_LATENCY = Histogram(
    "voiceai_tts_latency_seconds",
    "Text-to-speech synthesis latency",
    buckets=[0.05, 0.1, 0.25, 0.5, 1.0, 2.0],
)

# ── Usage ─────────────────────────────────────────────────────────────────────

STT_SECONDS = Counter(
    "voiceai_stt_seconds_total",
    "Cumulative STT audio seconds processed",
)

LLM_INPUT_TOKENS = Counter(
    "voiceai_llm_input_tokens_total",
    "Cumulative LLM prompt tokens",
)

LLM_OUTPUT_TOKENS = Counter(
    "voiceai_llm_output_tokens_total",
    "Cumulative LLM completion tokens",
)

TTS_CHARS = Counter(
    "voiceai_tts_chars_total",
    "Cumulative TTS characters synthesised",
)

# ── Cost ──────────────────────────────────────────────────────────────────────

ESTIMATED_COST_USD = Counter(
    "voiceai_estimated_cost_usd_total",
    "Cumulative estimated cost in USD",
    ["component"],  # stt | llm | tts
)

# ── Rate limiting ─────────────────────────────────────────────────────────────

RATE_LIMIT_HITS = Counter(
    "voiceai_rate_limit_hits_total",
    "Total rate-limit rejections",
    ["limit_type"],  # concurrency | quota_stt | quota_llm | quota_tts
)

# ── Auth ──────────────────────────────────────────────────────────────────────

AUTH_FAILURES = Counter(
    "voiceai_auth_failures_total",
    "JWT validation failures",
    ["reason"],  # missing | expired | invalid
)

AUTH_SUCCESSES = Counter(
    "voiceai_auth_successes_total",
    "Successful JWT validations",
)

# ── Circuit breaker ───────────────────────────────────────────────────────────

CIRCUIT_BREAKER_STATE = Gauge(
    "voiceai_circuit_breaker_state",
    "Circuit breaker state (0=CLOSED, 1=HALF_OPEN, 2=OPEN)",
    ["provider"],
)

CIRCUIT_BREAKER_TRIPS = Counter(
    "voiceai_circuit_breaker_trips_total",
    "Number of times a circuit breaker opened",
    ["provider"],
)

# ── HTTP ──────────────────────────────────────────────────────────────────────

HTTP_REQUEST_DURATION = Histogram(
    "voiceai_http_request_duration_seconds",
    "HTTP request duration",
    ["method", "endpoint", "status_code"],
    buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 5.0],
)
