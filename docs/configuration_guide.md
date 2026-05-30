# Configuration Guide

How to add new skills, extend parameter schemas, and configure the runtime.

---

## Adding a New Skill

### Step 1 — Create the skill file

Create `app/skills/<your_skill>.py`. Subclass `BaseSkill` and fill in the five required class attributes plus `execute()`.

```python
# app/skills/finance_skill.py
from app.models.schemas import ParameterSchema
from app.skills.base_skill import BaseSkill


class FinanceSkill(BaseSkill):
    skill_name = "finance_analytics"
    description = "Query financial KPIs and variance reports."
    required_scope = "read"           # "read" or "admin"
    actions = ["get_variance", "get_budget_summary"]
    parameters_schema = [
        ParameterSchema(
            name="cost_center",
            type="string",
            required=True,
            description="SAP cost center code (e.g. CC-1001).",
        ),
        ParameterSchema(
            name="period",
            type="string",
            required=False,
            description="Fiscal period in YYYY-MM format.",
            allowed_values=None,      # None = free text; list = validated enum
        ),
    ]

    def execute(self, action: str, parameters: dict, context: list[dict]) -> dict:
        self.validate_action(action)
        self.validate_required_params(parameters, required=["cost_center"])

        if action == "get_variance":
            return self._get_variance(parameters)
        if action == "get_budget_summary":
            return self._get_budget_summary(parameters)

    def _get_variance(self, params: dict) -> dict:
        # Replace with real data source call
        return {
            "cost_center": params["cost_center"],
            "variance_pct": -4.2,
            "period": params.get("period", "current"),
        }

    def _get_budget_summary(self, params: dict) -> dict:
        return {
            "cost_center": params["cost_center"],
            "total_budget_usd": 500_000,
            "spent_usd": 312_000,
        }
```

### Step 2 — Register in `app/main.py`

Open [app/main.py](../app/main.py) and add one line to `_SKILL_REGISTRY`:

```python
from app.skills.finance_skill import FinanceSkill

_SKILL_REGISTRY: dict[str, BaseSkill] = {
    "process_intelligence": ProcessIntelligenceSkill(),
    "finance_analytics": FinanceSkill(),          # ← add this
}
```

That's it. The new skill is immediately visible on `GET /api/v1/skill/list` and executable via `POST /api/v1/skill/execute`.

---

## Parameter Mapping Guide

### ParameterSchema fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `name` | `str` | yes | Key used in the `parameters` dict of the API request |
| `type` | `str` | yes | Human-readable type hint (`"string"`, `"integer"`, `"boolean"`) |
| `required` | `bool` | yes | Whether `validate_required_params` will reject requests missing this key |
| `description` | `str` | yes | Shown in `GET /api/v1/skill/list` — write for API consumers |
| `allowed_values` | `list[str] \| None` | no | Documents valid options; add enforcement in `execute()` if you want runtime validation |

### Enforcing `allowed_values` at runtime

`allowed_values` in the schema is documentation only — the framework does not auto-validate it. To enforce it:

```python
def execute(self, action, parameters, context):
    self.validate_action(action)
    metric = parameters.get("metric")
    allowed = ["throughput", "quality", "time", "cost"]
    if metric and metric not in allowed:
        raise ValueError(f"'metric' must be one of {allowed}, got '{metric}'")
    ...
```

`ValueError` raised inside `execute()` is caught by the router and returned as `HTTP 400`.

---

## Permission Scopes

### Available scopes

| Scope | Intended use |
|-------|-------------|
| `read` | Query-only actions — summaries, KPIs, analysis |
| `admin` | Write/trigger actions — future use (e.g. raising a ticket, updating a record) |

### Setting a skill's required scope

Set `required_scope` on the class:

```python
class MyAdminSkill(BaseSkill):
    required_scope = "admin"
    ...
```

The `execute_skill` router in `main.py` checks this against the token's scopes before calling `execute()`.

### Adding a new scope

1. Add the scope string to a user's entry in `_USERS_DB` in [app/auth/token_auth.py](../app/auth/token_auth.py).
2. Set `required_scope = "your_new_scope"` on any skill that needs it.
3. No other changes needed — the check is fully dynamic.

---

## Adding a New Test User

Edit `_USERS_DB` in [app/auth/token_auth.py](../app/auth/token_auth.py):

```python
_USERS_DB = {
    "admin":   {"password": "admin123",   "scopes": ["read", "admin"]},
    "analyst": {"password": "analyst123", "scopes": ["read"]},
    "viewer":  {"password": "viewer123",  "scopes": ["read"]},   # ← new
}
```

In production, replace this dict with a DB lookup and use bcrypt hashing via passlib (already installed):

```python
from passlib.context import CryptContext
_pwd_ctx = CryptContext(schemes=["bcrypt"])

def authenticate_user(username, password):
    user = db.get_user(username)
    if not user or not _pwd_ctx.verify(password, user.hashed_password):
        raise HTTPException(401, ...)
```

---

## Adjusting the Context Window

The session store keeps the last `MAX_CONTEXT_TURNS` turns (default: 10). Change it in [app/core/response_flow.py](../app/core/response_flow.py):

```python
MAX_CONTEXT_TURNS = 20   # keep last 20 user+assistant turn pairs
```

Each turn adds 2 messages to the LLM context (one `user`, one `assistant`), so raising this increases Claude API token usage per call.

---

## Swapping the LLM Model

Change the `model` argument in `enrich_response()` inside [app/core/response_flow.py](../app/core/response_flow.py):

```python
response = await client.messages.create(
    model="claude-opus-4-8",    # upgrade to Opus for more complex reasoning
    max_tokens=1024,
    ...
)
```

Available Anthropic model IDs as of the project's knowledge cutoff:

| Model | ID | Best for |
|-------|----|----------|
| Claude Haiku 4.5 | `claude-haiku-4-5-20251001` | Low-latency, high-volume |
| Claude Sonnet 4.6 | `claude-sonnet-4-6` | Balanced quality/cost |
| Claude Opus 4.8 | `claude-opus-4-8` | Highest reasoning capability |

---

## Customising the LLM System Prompt

Edit `_SYSTEM_PROMPT` in [app/core/response_flow.py](../app/core/response_flow.py). The prompt instructs Claude to:

- Return **only** a JSON object (no prose, no markdown fences)
- Keep the `narrative` field under 60 words
- Suggest 1–3 `next_actions` drawn from the skill's action list
- Never fabricate numbers — only reference data in the `skill_result`

If you change the response schema expected from the LLM, update `_parse_llm_response()` in the same file to match.
