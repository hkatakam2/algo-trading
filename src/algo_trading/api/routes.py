"""API router registration and middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from algo_trading.config import Settings
from algo_trading.logging import get_logger

from . import account, auth, chart, kill_switch, mfa, orders, positions, system, trades, ws
from .errors import register_exception_handlers
from .rate_limit import RateLimiter
from .security import MFAService, MFAUnavailableError, TokenService

_EXEMPT_PATHS: set[str] = {
    "/health",
    "/health/ready",
    "/docs",
    "/openapi.json",
    "/chart/page",
    "/chart/auto-token",
}
logger = get_logger("API")


def register_api(app: FastAPI, settings: Settings) -> None:
    """Attach API routers, middleware, and shared services."""
    try:
        app.state.token_service = TokenService(settings)
    except RuntimeError as exc:
        logger.error("token_service_unavailable", error=str(exc))
        app.state.token_service = None
    try:
        app.state.mfa_service = MFAService(settings)
    except MFAUnavailableError:
        app.state.mfa_service = None
    app.state.rate_limiter = RateLimiter(
        per_minute=settings.api.rate_limit_per_minute,
        burst=settings.api.rate_limit_burst,
    )

    register_exception_handlers(app)
    _register_rate_limiter(app, settings)

    app.include_router(auth.router)
    app.include_router(mfa.router)
    app.include_router(account.router)
    app.include_router(positions.router)
    app.include_router(orders.router)
    app.include_router(trades.router)
    app.include_router(kill_switch.router)
    app.include_router(system.router)
    app.include_router(ws.router)
    app.include_router(chart.router)


def _register_rate_limiter(app: FastAPI, settings: Settings) -> None:
    @app.middleware("http")
    async def rate_limit_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        if request.url.path in _EXEMPT_PATHS:
            return await call_next(request)

        limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return await call_next(request)

        client_host = request.client.host if request.client else "unknown"
        allowed, remaining, reset = limiter.check(client_host)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"error": {"message": "rate_limited", "status": 429}},
                headers={"Retry-After": str(reset)},
            )

        response = await call_next(request)
        limit = settings.api.rate_limit_per_minute + settings.api.rate_limit_burst
        response.headers["X-RateLimit-Limit"] = str(limit)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        if reset > 0:
            response.headers["X-RateLimit-Reset"] = str(reset)
        return response
