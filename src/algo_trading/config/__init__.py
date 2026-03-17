"""Configuration management for the algo-trading system.

Usage:
    from algo_trading.config import get_settings, load_config

    # Load from YAML files with environment overrides
    settings = load_config(env="paper")

    # Access typed, validated configuration
    print(settings.risk.max_daily_loss)
    print(settings.broker.alpaca.base_url)
"""

from __future__ import annotations

from algo_trading.config.loader import get_settings, load_config
from algo_trading.config.models import Settings
from algo_trading.config.secrets import (
    AWSSecretsProvider,
    LocalSecretsProvider,
    SecretsProvider,
    create_secrets_provider,
)

__all__ = [
    "AWSSecretsProvider",
    "LocalSecretsProvider",
    "SecretsProvider",
    "Settings",
    "create_secrets_provider",
    "get_settings",
    "load_config",
]
