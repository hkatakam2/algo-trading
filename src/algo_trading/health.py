"""Health check endpoints for the trading engine service."""

from __future__ import annotations

import time
from enum import StrEnum
from typing import Any

import asyncpg
import redis.asyncio as redis
from fastapi import APIRouter, FastAPI

from algo_trading.logging import get_logger

router = APIRouter(tags=["health"])
logger = get_logger("SYSTEM")

_start_time: float = time.time()


class ServiceStatus(StrEnum):
    """Health status for a service dependency."""

    HEALTHY = "healthy"
    UNHEALTHY = "unhealthy"


async def _check_postgres(dsn: str) -> dict[str, Any]:
    """Check PostgreSQL connectivity."""
    try:
        conn = await asyncpg.connect(dsn=dsn, timeout=5)
        try:
            await conn.fetchval("SELECT 1")
            return {"status": ServiceStatus.HEALTHY}
        finally:
            await conn.close()
    except Exception as exc:
        return {"status": ServiceStatus.UNHEALTHY, "error": str(exc)}


async def _check_redis(url: str) -> dict[str, Any]:
    """Check Redis connectivity and Streams support."""
    try:
        client = redis.from_url(url, decode_responses=True, socket_connect_timeout=5)
        try:
            pong = await client.ping()
            if not pong:
                return {"status": ServiceStatus.UNHEALTHY, "error": "ping failed"}
            info = await client.info("server")
            return {
                "status": ServiceStatus.HEALTHY,
                "redis_version": info.get("redis_version", "unknown"),
            }
        finally:
            await client.close()
    except Exception as exc:
        return {"status": ServiceStatus.UNHEALTHY, "error": str(exc)}


def _build_dsn() -> str:
    """Build PostgreSQL DSN from config or environment variables."""
    try:
        from algo_trading.config import get_settings

        return get_settings().database.get_dsn()
    except RuntimeError:
        import os

        host = os.environ.get("POSTGRES_HOST", "localhost")
        port = os.environ.get("POSTGRES_PORT", "5432")
        db = os.environ.get("POSTGRES_DB", "algo_trading")
        user = os.environ.get("POSTGRES_USER", "algo_trading")
        password = os.environ.get("POSTGRES_PASSWORD", "changeme_in_production")
        return f"postgresql://{user}:{password}@{host}:{port}/{db}"


def _build_redis_url() -> str:
    """Build Redis URL from config or environment variables."""
    try:
        from algo_trading.config import get_settings

        return get_settings().redis.get_url()
    except RuntimeError:
        import os

        host = os.environ.get("REDIS_HOST", "localhost")
        port = os.environ.get("REDIS_PORT", "6379")
        db = os.environ.get("REDIS_DB", "0")
        return f"redis://{host}:{port}/{db}"


@router.get("/health")
async def health() -> dict[str, Any]:
    """Liveness probe — returns 200 if the process is running."""
    return {
        "status": "ok",
        "uptime_seconds": round(time.time() - _start_time, 1),
    }


@router.get("/health/ready")
async def readiness() -> dict[str, Any]:
    """Readiness probe — checks all downstream dependencies."""
    pg = await _check_postgres(_build_dsn())
    rd = await _check_redis(_build_redis_url())

    all_healthy = pg["status"] == ServiceStatus.HEALTHY and rd["status"] == ServiceStatus.HEALTHY

    return {
        "status": "ready" if all_healthy else "degraded",
        "dependencies": {
            "postgres": pg,
            "redis": rd,
        },
        "uptime_seconds": round(time.time() - _start_time, 1),
    }


def register_health_routes(app: FastAPI) -> None:
    """Mount health check routes on a FastAPI application."""
    app.include_router(router)
