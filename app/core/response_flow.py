from __future__ import annotations

import json
import os
from collections import defaultdict
from threading import Lock

from anthropic import AsyncAnthropic

from app.models.schemas import NextAction, SkillExecuteRequest, SkillExecuteResponse, SkillInfo

# ---------------------------------------------------------------------------
# Session store
# ---------------------------------------------------------------------------

MAX_CONTEXT_TURNS = 10  # each "turn" = one user message + one assistant reply

_sessions: dict[str, list[dict]] = defaultdict(list)
_lock = Lock()


def get_context(session_id: str) -> list[dict]:
    with _lock:
        return list(_sessions[session_id])


def _save_turn(session_id: str, user_content: str, assistant_content: str) -> None:
    with _lock:
        history = _sessions[session_id]
        history.append({"role": "user", "content": user_content})
        history.append({"role": "assistant", "content": assistant_content})
        # Trim to window: MAX_CONTEXT_TURNS turns × 2 messages each
        cap = MAX_CONTEXT_TURNS * 2
        if len(history) > cap:
            _sessions[session_id] = history[-cap:]


def context_turn_count(session_id: str) -> int:
    with _lock:
        return len(_sessions[session_id]) // 2


# ---------------------------------------------------------------------------
# LLM enrichment
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
You are Joule, SAP's AI assistant for process intelligence.
You receive structured data from a process mining skill and must produce a
concise, executive-quality analysis. Always respond with valid JSON only —
no markdown fences, no prose outside the JSON object.

Response schema:
{
  "narrative": "<2-3 sentence plain-language finding>",
  "confidence": <float 0.0-1.0>,
  "suggested_next_actions": [
    {"action": "<action_id>", "description": "<why>", "parameters": {}}
  ]
}

Rules:
- confidence reflects data completeness and analytical certainty
- suggest 1-3 next actions drawn from the skill's available actions
- keep narrative under 60 words
- never fabricate KPI numbers; reference only what is in skill_result
"""


def _build_messages(
    skill_info: SkillInfo,
    request: SkillExecuteRequest,
    skill_result: dict,
    history: list[dict],
) -> list[dict]:
    context_block = (
        f"Previous conversation turns ({len(history) // 2}):\n"
        + "\n".join(
            f"  [{m['role'].upper()}] {m['content'][:200]}" for m in history
        )
        if history
        else "No prior context."
    )

    user_message = (
        f"Skill: {skill_info.skill_name}\n"
        f"Action triggered: {request.action}\n"
        f"Parameters: {json.dumps(request.parameters)}\n"
        f"Available actions: {skill_info.actions}\n\n"
        f"Skill result:\n{json.dumps(skill_result, indent=2)}\n\n"
        f"Session context:\n{context_block}"
    )

    messages = []
    # Inject past session turns so the LLM has continuity
    for turn in history:
        messages.append(turn)
    messages.append({"role": "user", "content": user_message})
    return messages


def _parse_llm_response(raw: str) -> tuple[str, float, list[NextAction]]:
    """Parse the JSON blob returned by the LLM; fall back gracefully on error."""
    try:
        data = json.loads(raw)
        narrative: str = data.get("narrative", "")
        confidence: float = float(data.get("confidence", 0.8))
        confidence = max(0.0, min(1.0, confidence))
        raw_actions = data.get("suggested_next_actions", [])
        next_actions = [
            NextAction(
                action=a.get("action", ""),
                description=a.get("description", ""),
                parameters=a.get("parameters", {}),
            )
            for a in raw_actions
            if isinstance(a, dict)
        ]
        return narrative, confidence, next_actions
    except (json.JSONDecodeError, TypeError, ValueError):
        return raw[:500], 0.5, []


async def enrich_response(
    request: SkillExecuteRequest,
    skill_result: dict,
    skill_info: SkillInfo,
) -> SkillExecuteResponse:
    """
    Calls Claude to narrativise the raw skill result and suggest next steps.
    Falls back to a non-LLM response if ANTHROPIC_API_KEY is absent or the
    API call fails, so the service stays functional without credentials.
    """
    history = get_context(request.session_id)
    turns_used = len(history) // 2

    api_key = os.getenv("ANTHROPIC_API_KEY", "")
    llm_enhanced = False
    narrative = ""
    confidence = 0.85
    next_actions: list[NextAction] = []

    if api_key:
        try:
            client = AsyncAnthropic(api_key=api_key)
            messages = _build_messages(skill_info, request, skill_result, history)
            response = await client.messages.create(
                model="claude-3-5-haiku-20241022",
                max_tokens=512,
                system=_SYSTEM_PROMPT,
                messages=messages,
            )
            raw_text = response.content[0].text
            narrative, confidence, next_actions = _parse_llm_response(raw_text)
            llm_enhanced = True

            # Persist this turn into the session
            user_summary = f"[{request.action}] params={json.dumps(request.parameters)}"
            _save_turn(request.session_id, user_summary, narrative)

        except Exception:
            # LLM failure is non-fatal — return raw skill result
            pass

    if not next_actions:
        next_actions = _default_next_actions(skill_info, request.action)

    if not llm_enhanced:
        confidence = _heuristic_confidence(skill_result)

    enriched_result = dict(skill_result)
    if narrative:
        enriched_result["narrative"] = narrative

    return SkillExecuteResponse(
        skill_name=request.skill_name,
        action=request.action,
        session_id=request.session_id,
        result=enriched_result,
        confidence=confidence,
        suggested_next_actions=next_actions,
        context_turns_used=turns_used,
        llm_enhanced=llm_enhanced,
    )


# ---------------------------------------------------------------------------
# Fallback helpers (used when LLM is unavailable)
# ---------------------------------------------------------------------------

_NEXT_ACTION_SUGGESTIONS: dict[str, list[NextAction]] = {
    "summarize_process": [
        NextAction(
            action="analyze_bottleneck",
            description="Drill into bottlenecks identified in the summary.",
            parameters={},
        ),
        NextAction(
            action="get_kpi",
            description="Pull specific KPIs for this process.",
            parameters={},
        ),
    ],
    "get_kpi": [
        NextAction(
            action="analyze_bottleneck",
            description="Investigate process steps that may be causing KPI degradation.",
            parameters={},
        ),
    ],
    "analyze_bottleneck": [
        NextAction(
            action="summarize_process",
            description="Get a full process summary with health score context.",
            parameters={},
        ),
        NextAction(
            action="get_kpi",
            description="Review KPIs to quantify the business impact of bottlenecks.",
            parameters={},
        ),
    ],
}


def _default_next_actions(skill_info: SkillInfo, current_action: str) -> list[NextAction]:
    return _NEXT_ACTION_SUGGESTIONS.get(current_action, [])


def _heuristic_confidence(result: dict) -> float:
    if "health_score" in result:
        return round(0.6 + result["health_score"] * 0.35, 2)
    return 0.80
