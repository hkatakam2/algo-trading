"""Centralized exception handlers for API responses."""

from __future__ import annotations

import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from algo_trading.logging import get_logger

logger = get_logger("API")


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_exception_handler(_: Request, exc: HTTPException) -> JSONResponse:
        payload = {"error": {"message": exc.detail, "status": exc.status_code}}
        return JSONResponse(
            status_code=exc.status_code, content=payload, headers=exc.headers or None
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        payload = {
            "error": {
                "message": "validation_error",
                "status": 422,
                "details": exc.errors(),
            }
        }
        return JSONResponse(status_code=422, content=payload)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
        error_id = str(uuid.uuid4())
        logger.exception("unhandled_api_error", error_id=error_id, error=str(exc))
        payload = {
            "error": {
                "message": "internal_server_error",
                "status": 500,
                "error_id": error_id,
            }
        }
        return JSONResponse(status_code=500, content=payload)
