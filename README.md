# Voice AI Gateway

A high-concurrency, multi-user voice AI gateway built on the **Pipecat Quickstart Architecture**.

> **Deployment Troubleshooting** → See [DEPLOYMENT_FIXES.md](./DEPLOYMENT_FIXES.md) for a full record of every issue encountered during local deployment and the exact fixes applied.

## Features

| Feature | Implementation |
|---|---|
| ≤ 2s E2E latency | Async pipeline: STT → LLM → TTS with per-stage metrics |
| JWT auth | `python-jose` HS256 tokens; `/auth/token` + WS Bearer validation |
| Distributed rate limiting | Redis Set (concurrency cap) + INCRBYFLOAT (daily quotas) |
| Session management | In-memory `SessionManager` + async MySQL persistence |
| Circuit breaker | State-machine per upstream provider (CLOSED→OPEN→HALF_OPEN) |
| Observability | Prometheus metrics + Grafana dashboard + structured JSON logs |
| Cost tracking | Per-turn & per-session USD estimates; exposed on `/metrics` |
| Tool calling | `play_audio` LLM tool → immediate binary WebSocket frames |
| Gemini rate limiting | Global semaphore + 5s minimum interval (safe under 15 RPM free tier) |

---

## Quick Start (one command)

```bash
# 1. Clone
git clone <repo-url> && cd voice-ai-gateway

# 2. Configure (copy example, edit API keys)
cp .env.example .env
# Edit .env — set GOOGLE_API_KEY, DEEPGRAM_API_KEY, CARTESIA_API_KEY, JWT_SECRET_KEY

# 3. Start everything (from PowerShell/CMD — not WSL)
docker compose up --build
```

Services started:

| Service | URL |
|---|---|
| API | http://localhost:8000 |
| Swagger UI | http://localhost:8000/docs |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 (admin/admin) |

---

## Architecture

```
Client (Browser / App)
       │  WSS /ws/talk?token=<JWT>
       │  Binary audio frames ──►
       │  ◄── Binary audio frames
       │  ◄── JSON events (transcript, turn_complete, error)
       ▼
┌─────────────────────────────────────────────────────────┐
│                    FastAPI Gateway                       │
│                                                         │
│  ┌──────────┐   ┌──────────────┐   ┌────────────────┐  │
│  │ JWT Auth │──►│ Rate Limiter │──►│ SessionManager │  │
│  └──────────┘   │  (Redis)     │   └───────┬────────┘  │
│                 └──────────────┘           │            │
│                                     ┌──────▼──────┐    │
│                                     │ PipelineTask │    │
│                                     │             │    │
│                              ┌──────▼──────────────┐   │
│                              │   Circuit Breakers   │   │
│                              └──┬───────┬───────┬──┘   │
│                                 │       │       │       │
│                              Deepgram OpenAI Cartesia   │
│                               (STT)   (LLM)   (TTS)    │
└─────────────────────────────────────────────────────────┘
       │
       ▼
  MySQL (sessions, turns, users)   Redis (concurrency, quotas)
       │
  Prometheus ──► Grafana
```

### Pipeline stages (Pipecat architecture)

1. **VAD** – Silence detection via queue timeout (1.2s threshold, 5s max accumulation)
2. **STT** – Deepgram `nova-2`; raw PCM linear16, 16kHz mono
3. **LLM** – Google Gemini (`gemini-flash-latest`), with global rate limiter (12 RPM max)
4. **Tool execution** – `play_audio` sends binary frames to client immediately
5. **TTS** – Cartesia `sonic-english`; returns raw PCM bytes
6. **Transport** – Binary WebSocket frame → client

Each stage is wrapped in a **circuit breaker**. Latency is measured at every boundary.

---

## API Reference

### Authentication

```bash
# Register
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"username":"alice","email":"alice@example.com","password":"password123"}'

# Get token
TOKEN=$(curl -s -X POST http://localhost:8000/auth/token \
  -H "Content-Type: application/json" \
  -d '{"username":"alice","password":"password123"}' | jq -r .access_token)

# Connect voice WebSocket
wscat -c "ws://localhost:8000/ws/talk?token=$TOKEN"
```

### WebSocket Protocol

**Connect:** `ws://localhost:8000/ws/talk?token=<JWT>`

**Send:** Binary audio frames (16-bit PCM mono 16kHz WAV)

**Receive:**
```jsonc
// Speech transcript ready
{"type": "transcript", "text": "Hello world"}

// Turn complete with cost breakdown
{"type": "turn_complete", "e2e_ms": 1234.5, "cost": {"stt_usd": 0.00015, "llm_usd": 0.000045, "tts_usd": 0.0027, "total_usd": 0.002895}}

// Quota exceeded
{"type": "quota_exceeded", "detail": "Daily STT quota exceeded"}

// Provider unavailable (circuit open)
{"type": "error", "code": "provider_unavailable", "detail": "AI provider 'deepgram' is temporarily unavailable."}
```

**Close codes:**
- `4001` – Policy Violation (invalid/expired JWT, concurrency cap exceeded)
- `4000` – Internal server error
- `1000` – Normal closure

### Observability Endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | DB + Redis liveness; returns `"ok"` or `"degraded"` |
| `GET /metrics` | Prometheus exposition format |
| `GET /sessions` | Live session summaries |
| `GET /status` | Circuit breaker states + uptime |

---

## Rate Limiting

### Concurrency Cap

Uses a Redis **Set** per user keyed `voice:concurrency:<user_id>`.

- `SADD` on connect → `SCARD` check → if count > cap: `SREM` rollback → close `4001`
- `SREM` on clean disconnect
- Set has a 1-hour safety TTL to handle crash recovery

### Daily Quotas

Uses Redis `INCRBYFLOAT` keyed `voice:quota:<user_id>:<resource>:<date>`.

| Resource | Default limit |
|---|---|
| STT seconds | 3,600 s/day |
| LLM tokens | 100,000 tokens/day |
| TTS characters | 500,000 chars/day |

All limits are configurable via environment variables.

---

## Circuit Breaker

```
CLOSED ──(N failures)──► OPEN ──(recovery_timeout)──► HALF_OPEN
  ▲                                                        │
  └──────────────(success)────────────────────────────────┘
                         (failure)──► OPEN
```

| Setting | Default | Env var |
|---|---|---|
| Failure threshold | 5 | `CB_FAILURE_THRESHOLD` |
| Recovery timeout | 30s | `CB_RECOVERY_TIMEOUT` |
| Half-open max calls | 1 | `CB_HALF_OPEN_MAX_CALLS` |

One breaker instance per provider (`deepgram`, `openai`, `cartesia`). All breakers are visible in `/status` and on the Grafana dashboard.

---

## Scaling to 5,000+ Concurrent Calls

### Gateway vs Worker separation

```
                    ┌─────────────────┐
       Clients ────►│  Load Balancer  │
                    │  (nginx/ALB)    │
                    └────────┬────────┘
                             │
              ┌──────────────┼──────────────┐
              ▼              ▼              ▼
        ┌──────────┐  ┌──────────┐  ┌──────────┐
        │ Gateway  │  │ Gateway  │  │ Gateway  │  ← JWT auth, WS upgrade,
        │ Node 1   │  │ Node 2   │  │ Node N   │    rate limit (Redis)
        └────┬─────┘  └────┬─────┘  └────┬─────┘
             └─────────────┼─────────────┘
                           │ Task queue (Redis Streams / RabbitMQ)
              ┌────────────┼────────────┐
              ▼            ▼            ▼
        ┌──────────┐  ┌──────────┐  ┌──────────┐
        │ Worker   │  │ Worker   │  │ Worker   │  ← Heavy AI pipeline
        │ Node 1   │  │ Node 2   │  │ Node N   │    STT/LLM/TTS
        └──────────┘  └──────────┘  └──────────┘
```

**Gateway nodes** (stateless, lightweight):
- Handle JWT validation and WebSocket upgrade
- Push audio chunks to a Redis Stream keyed by `session_id`
- Receive response chunks from a per-session reply stream
- Scale to ~500 concurrent WS connections per 1 vCPU / 1 GB RAM

**Worker nodes** (compute-intensive):
- Pull audio from Redis Streams
- Run STT → LLM → TTS pipeline
- Push audio response back to reply stream
- Scale independently based on AI API throughput

**Redis cluster** (3-node minimum for HA):
- Separate Redis for session concurrency vs. task queue vs. quotas
- `CLUSTER SHARDS` distributes load across nodes

**MySQL** (primary + 2 read replicas):
- Writes (session create/update) go to primary
- Reads (usage history, user lookup) go to replicas
- Use PlanetScale or Aurora for managed horizontal scaling

---

## Resilience: Circuit Breaker Logic

The `CircuitBreaker` class in `app/core/circuit_breaker.py` implements the standard three-state machine:

1. **CLOSED** – All calls pass through. Failure count increments on each exception.
2. **OPEN** – All calls immediately raise `CircuitBreakerError`. A monotonic timer runs.
3. **HALF_OPEN** – After `recovery_timeout` seconds, one probe call is allowed.
   - Success → transition to CLOSED, reset failure count.
   - Failure → transition back to OPEN, restart timer.

Each upstream provider has its own independent breaker so a Deepgram outage does not block OpenAI. Breaker state is exported to Prometheus (`voiceai_circuit_breaker_state` gauge: 0=CLOSED, 1=HALF_OPEN, 2=OPEN) and visible in Grafana.

---

## Hot-path Optimization (JWT / Redis)

| Technique | Where | Benefit |
|---|---|---|
| `lru_cache(maxsize=1)` on `get_settings()` | `config.py` | Zero repeated env-var parsing |
| JWT HMAC-HS256 (not RS256) | `security.py` | Symmetric verify is ~3x faster than RSA |
| Redis Set for concurrency | `redis_client.py` | `SADD + SCARD` = 2 O(1) commands, no Lua |
| Redis `INCRBYFLOAT` for quotas | `redis_client.py` | Single atomic command, no round-trips |
| In-memory `SessionManager` | `session_manager.py` | All per-turn state reads are local; DB writes are fire-and-forget |
| `asyncio.Lock` (not threading.Lock) | `session_manager.py`, `circuit_breaker.py` | Zero GIL contention in the async event loop |
| No DB hit on WebSocket message receive | `voice.py` | Only 2 DB writes per session lifetime (create + destroy) |

---

## Cost Visibility

Every turn logs and exports cost broken down by component:

```json
{
  "type": "turn_complete",
  "e2e_ms": 1150.3,
  "cost": {
    "stt_usd": 0.00015,
    "llm_usd": 0.0000225,
    "tts_usd": 0.0027,
    "total_usd": 0.0028725
  },
  "session_cost": {
    "turns": 5,
    "stt_usd": 0.00075,
    "llm_usd": 0.00015,
    "tts_usd": 0.0135,
    "total_usd": 0.0144
  }
}
```

Prometheus counters (`voiceai_estimated_cost_usd_total{component="stt|llm|tts"}`) allow Grafana to show cost rate ($/hour) in real time.

---

## Running Tests

```bash
# Install deps
pip install -r requirements.txt

# Unit tests only (no infrastructure needed)
pytest tests/unit/ -v

# All tests
pytest -v --cov=app --cov-report=html

# Specific test file
pytest tests/unit/test_circuit_breaker.py -v
```

---

## Project Structure

```
voice-ai-gateway/
├── app/
│   ├── main.py                  # FastAPI factory + lifespan
│   ├── api/
│   │   ├── auth.py              # POST /auth/register, /auth/token
│   │   ├── voice.py             # WS /ws/talk
│   │   └── observability.py    # GET /health, /metrics, /sessions, /status
│   ├── core/
│   │   ├── config.py            # Settings (pydantic-settings)
│   │   ├── security.py          # JWT creation & validation
│   │   ├── circuit_breaker.py  # Three-state circuit breaker
│   │   ├── cost.py              # Cost estimation (stateless)
│   │   ├── logging.py           # Structured JSON logging
│   │   └── metrics.py           # All Prometheus metric definitions
│   ├── db/
│   │   ├── database.py          # SQLAlchemy async engine + session
│   │   ├── redis_client.py     # Redis singleton + concurrency/quota ops
│   │   ├── user_repo.py        # User data access layer
│   │   └── session_repo.py     # Session/turn data access layer
│   ├── middleware/
│   │   └── logging_middleware.py  # HTTP request logging + Prometheus
│   ├── models/
│   │   ├── orm.py               # SQLAlchemy ORM models
│   │   └── schemas.py           # Pydantic request/response schemas
│   ├── services/
│   │   ├── session_manager.py  # In-memory session state
│   │   ├── rate_limiter.py     # Redis-backed rate limiting service
│   │   └── pipeline.py          # STT → LLM → TTS pipeline (Pipecat-style)
│   └── tools/
│       └── play_audio.py        # LLM tool: play_audio
├── tests/
│   ├── unit/                    # Pure unit tests (no I/O)
│   └── integration/             # Tests against the FastAPI app (mocked infra)
├── infra/
│   ├── prometheus/              # prometheus.yml + alerts.yml
│   └── grafana/                 # Dashboard JSON + provisioning
├── scripts/
│   └── init.sql                 # MySQL initialization
├── alembic/                     # Database migration scripts
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Demo Video

> **[Link to demo video]** – *Add Loom/YouTube link here*

The demo covers:
1. JWT rejection (missing token → 4001, expired token → 4001)
2. Successful WebSocket connection and voice turn
3. Two simultaneous clients (multi-user concurrency)
4. Triggering the concurrency cap (3rd client → 4001)
5. Live `/metrics` walkthrough with Grafana dashboard

---

## Environment Variables Reference

See [`.env.example`](.env.example) for a full annotated list.

Key variables:

| Variable | Required | Default |
|---|---|---|
| `JWT_SECRET_KEY` | **Yes** | – |
| `LLM_PROVIDER` | No | `google` |
| `GOOGLE_API_KEY` | Yes (for real calls) | – (demo mode) |
| `GOOGLE_MODEL` | No | `gemini-flash-latest` |
| `OPENAI_API_KEY` | Only if `LLM_PROVIDER=openai` | – |
| `DEEPGRAM_API_KEY` | Yes (for real calls) | – (demo mode) |
| `CARTESIA_API_KEY` | Yes (for real calls) | – (demo mode) |
| `MYSQL_*` | Yes | see `.env.example` |
| `REDIS_*` | Yes | see `.env.example` |
| `MAX_CONCURRENT_CALLS_PER_USER` | No | `2` |
| `CB_FAILURE_THRESHOLD` | No | `5` |
| `CB_RECOVERY_TIMEOUT` | No | `30` |
