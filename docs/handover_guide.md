# Handover Guide

Architecture decisions, known limitations, and a roadmap for extending this prototype into a production system.

---

## Architecture Overview

```
HTTP Request
    │
    ▼
┌─────────────────────────────────┐
│          FastAPI (main.py)      │  ← router wiring, skill registry
│                                 │
│  POST /api/v1/skill/execute     │
│         │                       │
│   1. verify Bearer token        │  ← token_auth.py
│   2. check skill scope          │
│   3. look up skill in registry  │  ← _SKILL_REGISTRY dict
│   4. skill.execute()            │  ← process_skill.py (or any BaseSkill)
│   5. enrich_response()          │  ← response_flow.py
│         │                       │
│    ┌────┴─────┐                 │
│    │ Session  │                 │  ← in-memory dict, thread-safe
│    │  Store   │                 │
│    └────┬─────┘                 │
│         │                       │
│    ┌────┴──────────┐            │
│    │ Claude API    │            │  ← AsyncAnthropic client
│    │ (optional)    │            │
│    └───────────────┘            │
└─────────────────────────────────┘
    │
    ▼
SkillExecuteResponse (JSON)
```

### Why FastAPI?

FastAPI gives us async support (critical for non-blocking LLM calls), automatic OpenAPI docs, and native Pydantic v2 integration. The `async def execute_skill` router offloads the Claude API call without blocking the uvicorn worker.

### Why an abstract `BaseSkill`?

The registry pattern (`_SKILL_REGISTRY` dict) decouples skill discovery from skill logic. Adding a skill requires zero changes to the framework — only one import and one dict entry in `main.py`. This mirrors how Joule's BTP platform registers skills via metadata rather than hard-coded routing.

### Why JWT over API keys?

JWTs embed scopes in the token payload, eliminating a DB lookup on every request. For a stateless prototype this is ideal. The `exp` claim handles expiry without a token revocation list.

### Why in-memory session store?

For a portfolio prototype, a thread-safe `defaultdict` is sufficient and has zero infrastructure dependencies. The design is deliberately isolated in `response_flow.py` behind `get_context()` and `_save_turn()` so it can be swapped for Redis without touching any other file.

### Why does LLM enrichment degrade gracefully?

The Claude call is wrapped in a `try/except`. If `ANTHROPIC_API_KEY` is absent or the API is unreachable, the service returns the raw skill result with heuristic confidence and pre-computed next actions. This makes the prototype demonstrable without API credentials.

---

## File-by-File Responsibilities

| File | Single responsibility |
|------|-----------------------|
| `app/main.py` | HTTP routing, skill registry, global error handler |
| `app/models/schemas.py` | All data shapes — request, response, auth, discovery |
| `app/skills/base_skill.py` | Contract (ABC) every skill must fulfil |
| `app/skills/process_skill.py` | Skill logic + mock data; no HTTP or auth concerns |
| `app/auth/token_auth.py` | JWT lifecycle + FastAPI dependency for scope checking |
| `app/core/response_flow.py` | Session management + LLM call + response assembly |
| `tests/test_skills.py` | Behaviour tests via `TestClient`; no mocks |

---

## Known Limitations

### 1. In-memory session store is not persistent

Sessions are lost on server restart. Suitable for demos; not for production.

**Fix:** Replace `_sessions` dict with Redis (via `redis-py` or `aioredis`). The `get_context()` / `_save_turn()` API surface is already isolated for this swap.

### 2. Passwords are stored in plaintext

`_USERS_DB` in `token_auth.py` stores passwords as strings for readability. This is intentional for a prototype demo.

**Fix:** Hash with bcrypt using `passlib` (already installed):
```python
from passlib.context import CryptContext
_pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
# store: _pwd_ctx.hash("admin123")
# verify: _pwd_ctx.verify(plain, hashed)
```

### 3. No token revocation

JWTs expire after 60 minutes but cannot be invalidated before expiry (e.g. on logout).

**Fix:** Maintain a blocklist in Redis keyed by `jti` (JWT ID claim). Check the blocklist in `get_current_user()`.

### 4. Single-process session store is not horizontally scalable

`_sessions` is a module-level dict. Running multiple uvicorn workers (`--workers 4`) means each worker has its own copy — session context will not be shared.

**Fix:** Externalise to Redis (same fix as limitation 1). With a shared session store, any worker can serve any request in a session.

### 5. LLM prompt is not sanitised against injection

The `user_content` string in `_build_messages()` embeds raw `parameters` values. A caller with a `Bearer` token could craft a `process_name` value designed to manipulate the LLM.

**Fix:** Sanitise or JSON-encode all user-supplied strings before interpolating into the prompt. Alternatively, place user data in a separate `role: tool` message block rather than the system or user turn.

### 6. Mock data only

`_PROCESSES` in `process_skill.py` is a Python dict. There is no real SAP connection.

**Fix:** Replace each `_PROCESSES[name]` lookup with a call to SAP's Process Intelligence / Signavio REST API, or a local database seeded from exported CSV data.

### 7. No rate limiting

Any valid token can call `POST /api/v1/skill/execute` at unlimited frequency.

**Fix:** Add `slowapi` middleware (a FastAPI-compatible rate limiter backed by Redis):
```python
from slowapi import Limiter
from slowapi.util import get_remote_address
limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter

@skill_router.post("/execute")
@limiter.limit("30/minute")
async def execute_skill(request: Request, ...):
    ...
```

---

## How to Extend

### Add a second skill

See [configuration_guide.md](configuration_guide.md). The only files to touch are:
1. Create `app/skills/<name>.py`
2. Add one line to `_SKILL_REGISTRY` in `main.py`

### Add an `admin`-gated write action

1. Create a skill with `required_scope = "admin"` and an action that mutates state (e.g. `raise_ticket`).
2. Only tokens issued to `admin` users will be able to call it — `analyst` tokens will receive `HTTP 403`.

### Replace mock data with a real data source

All data access is inside the `_summarize`, `_get_kpi`, `_analyze_bottleneck` private methods of `ProcessIntelligenceSkill`. Replace the `_PROCESSES` dict lookup in those methods with your preferred data layer (SQL, REST API, cache). No other files change.

### Add streaming responses

The Anthropic SDK supports streaming via `client.messages.stream()`. Replace the `await client.messages.create(...)` block in `response_flow.py` with the streaming context manager and yield chunks through a FastAPI `StreamingResponse`.

### Move session store to Redis

```python
# app/core/response_flow.py
import redis.asyncio as redis

_redis = redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379"))
MAX_CONTEXT_TURNS = 10

async def get_context(session_id: str) -> list[dict]:
    raw = await _redis.lrange(f"session:{session_id}", 0, -1)
    return [json.loads(m) for m in raw]

async def _save_turn(session_id: str, user: str, assistant: str) -> None:
    key = f"session:{session_id}"
    pipe = _redis.pipeline()
    pipe.rpush(key, json.dumps({"role": "user", "content": user}))
    pipe.rpush(key, json.dumps({"role": "assistant", "content": assistant}))
    pipe.ltrim(key, -(MAX_CONTEXT_TURNS * 2), -1)
    pipe.expire(key, 86400)   # 24-hour TTL
    await pipe.execute()
```

---

## Deployment Checklist

Before promoting to any shared environment:

- [ ] Set `JWT_SECRET_KEY` to a cryptographically random 256-bit value
- [ ] Set `ANTHROPIC_API_KEY` from a secrets manager (not hardcoded)
- [ ] Replace plaintext passwords with bcrypt hashes
- [ ] Externalise session store to Redis
- [ ] Add rate limiting (`slowapi`)
- [ ] Run behind a reverse proxy (nginx / Caddy) for TLS termination
- [ ] Set `uvicorn --workers` to match CPU count (requires Redis session store first)
- [ ] Add structured logging (`structlog` or `python-json-logger`) for observability
- [ ] Pin `requirements.txt` to exact versions for reproducible builds
