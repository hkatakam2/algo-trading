"""Configuration loader with YAML parsing, environment overrides, and hot-reload.

Loading order (later wins):
    1. config/base.yaml         — shared defaults
    2. config/{env}.yaml        — environment-specific overrides
    3. Environment variables    — ALGO_* prefix overrides (future)

Hot-reload:
    Call ``reload_config()`` to re-read YAML files and re-validate.
    Changes to risk limits, symbols, and strategy params take effect
    immediately. Changes to broker, database, or redis settings
    require a full restart (documented via ``RESTART_REQUIRED_SECTIONS``).
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

from algo_trading.config.models import Environment, Settings

logger = logging.getLogger(__name__)

# Sections that require a process restart to take effect
RESTART_REQUIRED_SECTIONS: frozenset[str] = frozenset(
    {
        "broker",
        "database",
        "redis",
        "api",
        "secrets",
    }
)

# Module-level singleton
_settings: Settings | None = None


# Default config directory — check ALGO_CONFIG_DIR env var, then /app/config
# (Docker), then relative to project root (local dev).
def _default_config_dir() -> Path:
    env_dir = os.environ.get("ALGO_CONFIG_DIR")
    if env_dir:
        return Path(env_dir)
    # Docker container layout: /app/config/
    docker_path = Path("/app/config")
    if docker_path.is_dir():
        return docker_path
    # Local development: relative to source tree
    return Path(__file__).resolve().parent.parent.parent.parent / "config"


_DEFAULT_CONFIG_DIR = _default_config_dir()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override dict into base dict.

    - Scalar values in override replace base values.
    - Dicts are merged recursively.
    - Lists in override replace base lists entirely.
    """
    merged = base.copy()
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _load_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML file and return its contents as a dict."""
    if not path.exists():
        logger.warning("Config file not found: %s", path)
        return {}
    with open(path) as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def _resolve_env(env_name: str | None) -> Environment:
    """Determine the active environment from argument or ALGO_ENV env var."""
    raw: str = env_name if env_name is not None else os.environ.get("ALGO_ENV", "dev")
    try:
        return Environment(raw.lower())
    except ValueError:
        valid = ", ".join(e.value for e in Environment)
        msg = f"Invalid environment '{raw}'. Must be one of: {valid}"
        raise ValueError(msg) from None


def load_config(
    env: str | None = None,
    config_dir: Path | str | None = None,
) -> Settings:
    """Load, merge, validate, and return the application Settings.

    Args:
        env: Environment name ("dev", "paper", "live"). Falls back to
             the ALGO_ENV environment variable, then defaults to "dev".
        config_dir: Path to the config directory containing YAML files.
                    Defaults to the project's ``config/`` directory.

    Returns:
        A fully validated ``Settings`` instance.

    Raises:
        ValueError: If the environment name is invalid.
        pydantic.ValidationError: If the merged config fails validation.
    """
    global _settings

    environment = _resolve_env(env)
    cfg_dir = Path(config_dir) if config_dir else _DEFAULT_CONFIG_DIR

    # 1. Load base config
    base = _load_yaml(cfg_dir / "base.yaml")

    # 2. Load environment overlay
    env_overlay = _load_yaml(cfg_dir / f"{environment.value}.yaml")

    # 3. Merge: env overlay wins over base
    merged = _deep_merge(base, env_overlay)

    # 4. Inject the environment name
    merged["env"] = environment.value

    # 5. Validate with Pydantic
    _settings = Settings.model_validate(merged)

    logger.info(
        "Configuration loaded: env=%s, symbols=%d, trading_enabled=%s",
        _settings.env.value,
        len(_settings.symbols.watchlist),
        _settings.trading.enabled,
    )

    return _settings


def get_settings() -> Settings:
    """Return the current Settings singleton.

    Raises:
        RuntimeError: If ``load_config()`` has not been called yet.
    """
    if _settings is None:
        msg = "Configuration not loaded. Call load_config() first."
        raise RuntimeError(msg)
    return _settings


def reload_config(
    config_dir: Path | str | None = None,
) -> tuple[Settings, list[str]]:
    """Re-read config files and return updated settings + restart warnings.

    Returns:
        A tuple of (new_settings, restart_warnings) where restart_warnings
        is a list of section names that changed but require a restart.
    """
    if _settings is None:
        msg = "Cannot reload — config was never loaded. Call load_config() first."
        raise RuntimeError(msg)

    old_settings = _settings
    new_settings = load_config(env=old_settings.env.value, config_dir=config_dir)

    # Detect changes in restart-required sections
    restart_warnings: list[str] = []
    for section in RESTART_REQUIRED_SECTIONS:
        old_val = getattr(old_settings, section)
        new_val = getattr(new_settings, section)
        if old_val != new_val:
            restart_warnings.append(section)
            logger.warning(
                "Config section '%s' changed but requires restart to take effect",
                section,
            )

    if not restart_warnings:
        logger.info("Configuration reloaded successfully — all changes applied")
    else:
        logger.warning(
            "Configuration reloaded — restart required for: %s",
            ", ".join(restart_warnings),
        )

    return new_settings, restart_warnings
