"""Watchdog Lambda handler — placeholder for deployment packaging.

The actual watchdog logic lives in src/algo_trading/watchdog/.
This stub is used by Terraform to create the initial Lambda deployment package.
Replace with a proper build artifact in the CI/CD pipeline.
"""

import json
from http.client import HTTPConnection


def lambda_handler(event: dict, context: object) -> dict:
    """Check trading engine health and trigger alerts if unhealthy."""
    host = "trading-engine"
    port = 8000
    path = "/health/ready"

    try:
        conn = HTTPConnection(host, port, timeout=10)
        conn.request("GET", path)
        resp = conn.getresponse()
        status = resp.status
        body = json.loads(resp.read().decode())
    except Exception as exc:
        return {
            "statusCode": 500,
            "body": json.dumps({"healthy": False, "error": str(exc)}),
        }

    healthy = status == 200
    return {
        "statusCode": 200 if healthy else 503,
        "body": json.dumps({"healthy": healthy, "detail": body}),
    }
