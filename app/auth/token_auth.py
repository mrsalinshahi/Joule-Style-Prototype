from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt

from app.models.schemas import TokenData, TokenResponse

# ---------------------------------------------------------------------------
# Configuration — override SECRET_KEY via environment variable in production
# ---------------------------------------------------------------------------

SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "dev-secret-CHANGE-before-deploying-to-prod")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60

# ---------------------------------------------------------------------------
# User store — swap for a real DB in production
# ---------------------------------------------------------------------------
# Scopes:
#   "read"  — query skills (summarize, get_kpi, analyze_bottleneck)
#   "admin" — everything in "read" plus write/action-triggering endpoints
# ---------------------------------------------------------------------------

_USERS_DB: dict[str, dict] = {
    "admin": {
        "password": "admin123",
        "scopes": ["read", "admin"],
    },
    "analyst": {
        "password": "analyst123",
        "scopes": ["read"],
    },
}

# ---------------------------------------------------------------------------
# Token creation
# ---------------------------------------------------------------------------


def create_access_token(username: str, scopes: list[str]) -> TokenResponse:
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": username,
        "scopes": scopes,
        "exp": expire,
    }
    token = jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        scopes=scopes,
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


def authenticate_user(username: str, password: str) -> TokenResponse:
    user = _USERS_DB.get(username)
    if not user or user["password"] != password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return create_access_token(username, user["scopes"])


# ---------------------------------------------------------------------------
# Token verification dependency
# ---------------------------------------------------------------------------

_bearer_scheme = HTTPBearer()


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(_bearer_scheme)],
) -> TokenData:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(credentials.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        username: str | None = payload.get("sub")
        scopes: list[str] = payload.get("scopes", [])
        if username is None:
            raise credentials_exception
        return TokenData(username=username, scopes=scopes)
    except JWTError:
        raise credentials_exception


# ---------------------------------------------------------------------------
# Permission scope guard — use as a FastAPI dependency
# ---------------------------------------------------------------------------


def require_scope(required: str):
    """
    Returns a FastAPI dependency that raises HTTP 403 when the token's
    scopes do not include `required`.

    Usage:
        @router.post("/endpoint")
        def endpoint(token: Annotated[TokenData, Depends(require_scope("admin"))]):
            ...
    """

    def _check(token: Annotated[TokenData, Depends(get_current_user)]) -> TokenData:
        if required not in token.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Scope '{required}' required. Token has: {token.scopes}",
            )
        return token

    return _check
