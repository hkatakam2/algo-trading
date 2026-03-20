"""Watchdog Lambda handler — in-VPC health monitor for the trading engine.

Deployed in the same VPC as the trading engine (us-east-1). Checks the
health endpoint directly over the private network. Reads Alpaca watchdog
credentials from Secrets Manager for emergency close operations.

Environment variables:
    ENVIRONMENT: Deployment environment (production, staging)
    SECRETS_PROVIDER: Secrets backend ("aws" for Secrets Manager)
    AWS_SECRET_NAME: Secrets Manager secret name for watchdog credentials
"""

import json
import logging
import os
from http.client import HTTPConnection

import boto3

logger = logging.getLogger("watchdog")
logger.setLevel(logging.INFO)

# Module-level clients (reused across warm invocations)
_secrets_client = None
_cached_secret: dict[str, str] | None = None


def _get_secrets_client():  # noqa: ANN202
    global _secrets_client
    if _secrets_client is None:
        _secrets_client = boto3.client("secretsmanager")
    return _secrets_client


def _get_secret() -> dict[str, str]:
    """Retrieve watchdog credentials from Secrets Manager with caching."""
    global _cached_secret
    if _cached_secret is not None:
        return _cached_secret

    secret_name = os.environ.get("AWS_SECRET_NAME", "algo-trading/watchdog")
    client = _get_secrets_client()
    response = client.get_secret_value(SecretId=secret_name)
    _cached_secret = json.loads(response["SecretString"])
    return _cached_secret


def lambda_handler(event: dict, context: object) -> dict:
    """Check trading engine health and trigger alerts if unhealthy.

    In-VPC variant: connects to the trading engine directly on port 8000
    via the private network.
    """
    host = os.environ.get("HEALTH_CHECK_HOST", "trading-engine")
    port = int(os.environ.get("HEALTH_CHECK_PORT", "8000"))
    path = "/health/ready"

    try:
        conn = HTTPConnection(host, port, timeout=10)
        conn.request("GET", path, headers={"User-Agent": "algo-trading-watchdog/1.0"})
        resp = conn.getresponse()
        status = resp.status
        body = json.loads(resp.read().decode())
        conn.close()
    except Exception as exc:
        logger.error("Health check connection failed: %s", exc)
        return {
            "statusCode": 500,
            "body": json.dumps({"healthy": False, "error": str(exc)}),
        }

    if status != 200:
        logger.warning("Health check returned status %d", status)
        return {
            "statusCode": 503,
            "body": json.dumps({"healthy": False, "status_code": status, "detail": body}),
        }

    health_status = body.get("status", "")
    healthy = health_status in ("ready", "ok")

    if not healthy:
        logger.warning("Engine reported unhealthy status: %s", health_status)

    # Verify secrets access works (validates IAM + secret configuration)
    secret_ok = False
    try:
        secret = _get_secret()
        secret_ok = bool(secret.get("ALPACA_WATCHDOG_API_KEY"))
    except Exception as exc:
        logger.warning("Failed to read watchdog secret: %s", exc)

    return {
        "statusCode": 200 if healthy else 503,
        "body": json.dumps(
            {
                "healthy": healthy,
                "detail": body,
                "secrets_accessible": secret_ok,
            }
        ),
    }
