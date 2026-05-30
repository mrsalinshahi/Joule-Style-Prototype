from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from fastapi.responses import JSONResponse

from app.auth.token_auth import authenticate_user, get_current_user, require_scope
from app.core.response_flow import enrich_response
from app.models.schemas import (
    ErrorResponse,
    SkillExecuteRequest,
    SkillExecuteResponse,
    SkillListResponse,
    TokenData,
    TokenRequest,
    TokenResponse,
)
from app.skills.base_skill import BaseSkill
from app.skills.process_skill import ProcessIntelligenceSkill

# ---------------------------------------------------------------------------
# Skill registry — register every skill instance here
# ---------------------------------------------------------------------------

_SKILL_REGISTRY: dict[str, BaseSkill] = {
    "process_intelligence": ProcessIntelligenceSkill(),
}


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Joule-Style AI Skill Prototype",
    description=(
        "A portfolio project mimicking how SAP's Joule AI assistant exposes "
        "process intelligence skills via a secure, context-aware REST API."
    ),
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)


# ---------------------------------------------------------------------------
# Auth router  —  POST /api/v1/auth/token
# ---------------------------------------------------------------------------

auth_router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@auth_router.post(
    "/token",
    response_model=TokenResponse,
    summary="Generate a Bearer token",
    responses={401: {"model": ErrorResponse}},
)
def login(body: TokenRequest) -> TokenResponse:
    return authenticate_user(body.username, body.password)


# ---------------------------------------------------------------------------
# Skill router  —  /api/v1/skill/*
# ---------------------------------------------------------------------------

skill_router = APIRouter(prefix="/api/v1/skill", tags=["Skills"])


@skill_router.get(
    "/list",
    response_model=SkillListResponse,
    summary="List all registered skills and their parameter schemas",
)
def list_skills(
    _token: Annotated[TokenData, Depends(get_current_user)],
) -> SkillListResponse:
    skills = [s.get_info() for s in _SKILL_REGISTRY.values()]
    return SkillListResponse(total=len(skills), skills=skills)


@skill_router.post(
    "/execute",
    response_model=SkillExecuteResponse,
    summary="Execute a skill action",
    responses={
        400: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)
async def execute_skill(
    body: SkillExecuteRequest,
    token: Annotated[TokenData, Depends(get_current_user)],
) -> SkillExecuteResponse:
    skill = _SKILL_REGISTRY.get(body.skill_name)
    if skill is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Skill '{body.skill_name}' not found. Available: {list(_SKILL_REGISTRY)}",
        )

    # Enforce skill-level scope requirement
    if skill.required_scope not in token.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Skill '{body.skill_name}' requires scope '{skill.required_scope}'. "
                f"Token has: {token.scopes}"
            ),
        )

    try:
        from app.core.response_flow import get_context

        context = get_context(body.session_id)
        raw_result = skill.execute(body.action, body.parameters, context)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return await enrich_response(
        request=body,
        skill_result=raw_result,
        skill_info=skill.get_info(),
    )


# ---------------------------------------------------------------------------
# Health check  —  no auth required
# ---------------------------------------------------------------------------

@app.get("/health", tags=["Health"], summary="Liveness probe")
def health() -> dict:
    return {"status": "ok", "skills_registered": len(_SKILL_REGISTRY)}


# ---------------------------------------------------------------------------
# Wire routers
# ---------------------------------------------------------------------------

app.include_router(auth_router)
app.include_router(skill_router)


# ---------------------------------------------------------------------------
# Global exception handler for unhandled errors
# ---------------------------------------------------------------------------

@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error="InternalServerError",
            detail=str(exc),
            status_code=500,
        ).model_dump(),
    )
