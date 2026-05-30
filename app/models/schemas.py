from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


class TokenRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    scopes: list[str]
    expires_in: int


class TokenData(BaseModel):
    username: str
    scopes: list[str]


# ---------------------------------------------------------------------------
# Skill execution
# ---------------------------------------------------------------------------


class SkillExecuteRequest(BaseModel):
    skill_name: str = Field(..., examples=["process_intelligence"])
    action: str = Field(..., examples=["summarize_process"])
    parameters: dict[str, Any] = Field(default_factory=dict)
    session_id: str = Field(
        ...,
        description="Caller-supplied identifier; groups turns into one conversation context.",
        examples=["session-abc-123"],
    )


class NextAction(BaseModel):
    action: str
    description: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class SkillExecuteResponse(BaseModel):
    skill_name: str
    action: str
    session_id: str
    result: dict[str, Any]
    confidence: float = Field(ge=0.0, le=1.0)
    suggested_next_actions: list[NextAction]
    context_turns_used: int
    llm_enhanced: bool


# ---------------------------------------------------------------------------
# Skill registry / discovery
# ---------------------------------------------------------------------------


class ParameterSchema(BaseModel):
    name: str
    type: str
    required: bool
    description: str
    allowed_values: Optional[list[str]] = None


class SkillInfo(BaseModel):
    skill_name: str
    description: str
    required_scope: str
    actions: list[str]
    parameters: list[ParameterSchema]


class SkillListResponse(BaseModel):
    total: int
    skills: list[SkillInfo]


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class ErrorResponse(BaseModel):
    error: str
    detail: str
    status_code: int
