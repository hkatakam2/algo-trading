"""FastAPI dependencies for the API layer."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, cast

from fastapi import Depends, Header, HTTPException, Request, status

from algo_trading.config import get_settings
from algo_trading.system.engine import TradingEngine

from .security import MFAService, TokenClaims, TokenService, TokenValidationError


def get_engine(request: Request) -> TradingEngine:
    engine = cast(TradingEngine | None, getattr(request.app.state, "engine", None))
    if engine is None:
        raise HTTPException(status_code=503, detail="Trading engine not configured")
    return engine


def get_token_service(request: Request) -> TokenService:
    service = cast(TokenService | None, getattr(request.app.state, "token_service", None))
    if service is None:
        # Fall back to constructing on demand
        try:
            service = TokenService(get_settings())
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return service


def get_mfa_service(request: Request) -> MFAService:
    service = cast(MFAService | None, getattr(request.app.state, "mfa_service", None))
    if service is None:
        try:
            service = MFAService(get_settings())
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
    return service


def require_access_token(
    authorization: Annotated[str | None, Header(default=None, alias="Authorization")],
    token_service: Annotated[TokenService, Depends(get_token_service)],
) -> TokenClaims:
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        return token_service.decode(token, expected_type="access")
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def now_utc() -> datetime:
    return datetime.now(tz=UTC)
