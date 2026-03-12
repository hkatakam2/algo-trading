"""Authentication endpoints for the API."""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from algo_trading.config import get_settings

from .dependencies import get_token_service
from .models import LoginRequest, RefreshRequest, TokenResponse
from .security import TokenService, TokenValidationError

router = APIRouter(tags=["auth"])


def _authenticate(username: str, password: str) -> bool:
    settings = get_settings()
    try:
        expected_user, expected_password = settings.api.get_admin_credentials()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return secrets.compare_digest(username, expected_user) and secrets.compare_digest(
        password, expected_password
    )


@router.post("/auth/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    token_service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenResponse:
    if not _authenticate(payload.username, payload.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid_credentials")

    access_token, access_exp = token_service.create_access_token(payload.username)
    refresh_token, refresh_exp = token_service.create_refresh_token(payload.username)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        access_expires_at=access_exp,
        refresh_expires_at=refresh_exp,
    )


@router.post("/auth/refresh", response_model=TokenResponse)
def refresh(
    payload: RefreshRequest,
    token_service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenResponse:
    try:
        claims = token_service.decode(payload.refresh_token, expected_type="refresh")
    except TokenValidationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    access_token, access_exp = token_service.create_access_token(claims.subject)
    refresh_token, refresh_exp = token_service.create_refresh_token(claims.subject)

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        access_expires_at=access_exp,
        refresh_expires_at=refresh_exp,
    )
