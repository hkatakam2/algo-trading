"""Verify Grafana dashboards reference sample metrics."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_DASHBOARD_DIR = Path("config/grafana/dashboards")
_SAMPLE_METRICS = Path("tests/fixtures/sample_metrics.prom")


@pytest.mark.integration()
def test_dashboards_reference_known_metrics() -> None:
    metrics = _load_sample_metrics()
    dashboards = sorted(_DASHBOARD_DIR.glob("*.json"))
    assert dashboards, "No Grafana dashboards found to validate."

    for dashboard in dashboards:
        data = json.loads(dashboard.read_text())
        queries = list(_iter_panel_queries(data))
        assert queries, f"No panel queries found in {dashboard}."

        for expr in queries:
            referenced = _extract_metric_names(expr)
            missing = referenced - metrics
            assert (
                not missing
            ), f"Dashboard {dashboard} references unknown metrics: {sorted(missing)}"


def _load_sample_metrics() -> set[str]:
    metrics: set[str] = set()
    for line in _SAMPLE_METRICS.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        name = stripped.split("{", 1)[0].split(" ", 1)[0]
        if name:
            metrics.add(name)
    return metrics


def _iter_panel_queries(dashboard: dict) -> list[str]:
    queries: list[str] = []
    for panel in _iter_panels(dashboard.get("panels", [])):
        for target in panel.get("targets", []):
            expr = target.get("expr")
            if expr:
                queries.append(expr)
    return queries


def _iter_panels(panels: list[dict]) -> list[dict]:
    flat: list[dict] = []
    for panel in panels:
        flat.append(panel)
        nested = panel.get("panels")
        if isinstance(nested, list):
            flat.extend(_iter_panels(nested))
    return flat


def _extract_metric_names(expr: str) -> set[str]:
    label_names = _extract_label_names(expr)

    metrics: set[str] = set()
    for match in re.finditer(r"[a-zA-Z_:][a-zA-Z0-9_:]*", expr):
        name = match.group(0)
        if name in label_names:
            continue
        if name in _PROMQL_KEYWORDS:
            continue
        if _is_function_name(expr, match.end()):
            continue
        metrics.add(name)

    return metrics


def _is_function_name(expr: str, idx: int) -> bool:
    return re.match(r"\s*\(", expr[idx:]) is not None


def _extract_label_names(expr: str) -> set[str]:
    labels: set[str] = set()

    for match in re.finditer(r"\{([^}]*)\}", expr):
        for part in match.group(1).split(","):
            key = part.split("=", 1)[0].strip()
            if key:
                labels.add(key)

    for match in re.finditer(
        r"\b(by|without|on|ignoring|group_left|group_right)\s*\(([^)]*)\)", expr
    ):
        for part in match.group(2).split(","):
            key = part.strip()
            if key:
                labels.add(key)

    return labels


_PROMQL_KEYWORDS = {
    "by",
    "without",
    "on",
    "ignoring",
    "group_left",
    "group_right",
    "bool",
    "offset",
    "s",
    "m",
    "h",
    "d",
    "w",
    "y",
    "ms",
}
