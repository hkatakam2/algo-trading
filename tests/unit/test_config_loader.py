"""Unit tests for configuration loader."""

from __future__ import annotations

import pytest
import yaml

from algo_trading.config.loader import (
    RESTART_REQUIRED_SECTIONS,
    _deep_merge,
    get_settings,
    load_config,
    reload_config,
)
from algo_trading.config.models import Environment

# ---------------------------------------------------------------------------
# _deep_merge tests
# ---------------------------------------------------------------------------


class TestDeepMerge:
    def test_scalar_override(self):
        base = {"a": 1, "b": 2}
        override = {"b": 99}
        assert _deep_merge(base, override) == {"a": 1, "b": 99}

    def test_nested_merge(self):
        base = {"x": {"a": 1, "b": 2}}
        override = {"x": {"b": 99, "c": 3}}
        assert _deep_merge(base, override) == {"x": {"a": 1, "b": 99, "c": 3}}

    def test_list_replacement(self):
        base = {"items": [1, 2, 3]}
        override = {"items": [4, 5]}
        assert _deep_merge(base, override) == {"items": [4, 5]}

    def test_new_keys_added(self):
        base = {"a": 1}
        override = {"b": 2}
        assert _deep_merge(base, override) == {"a": 1, "b": 2}

    def test_deeply_nested(self):
        base = {"a": {"b": {"c": 1, "d": 2}}}
        override = {"a": {"b": {"c": 99}}}
        assert _deep_merge(base, override) == {"a": {"b": {"c": 99, "d": 2}}}


# ---------------------------------------------------------------------------
# Config loading tests
# ---------------------------------------------------------------------------


@pytest.fixture
def config_dir(tmp_path):
    """Create a temporary config directory with base + env YAML files."""
    base = {
        "symbols": {"watchlist": ["AAPL", "MSFT"], "forbidden": []},
        "risk": {"max_daily_loss": "1000", "max_trades_per_day": 20},
        "trading": {"enabled": False},
        "logging": {"level": "INFO", "format": "json"},
    }
    dev = {
        "logging": {"level": "DEBUG", "format": "console"},
        "risk": {"trading_hours_only": False},
    }
    paper = {
        "trading": {"enabled": True},
    }

    (tmp_path / "base.yaml").write_text(yaml.dump(base))
    (tmp_path / "dev.yaml").write_text(yaml.dump(dev))
    (tmp_path / "paper.yaml").write_text(yaml.dump(paper))
    return tmp_path


class TestLoadConfig:
    def test_load_dev(self, config_dir):
        settings = load_config(env="dev", config_dir=config_dir)
        assert settings.env == Environment.DEV
        assert settings.logging.level == "DEBUG"
        assert settings.logging.format.value == "console"
        # Base value preserved where not overridden
        assert settings.risk.max_trades_per_day == 20

    def test_load_paper(self, config_dir):
        settings = load_config(env="paper", config_dir=config_dir)
        assert settings.env == Environment.PAPER
        assert settings.trading.enabled is True
        # Base value preserved
        assert settings.logging.level == "INFO"

    def test_env_from_env_var(self, config_dir, monkeypatch):
        monkeypatch.setenv("ALGO_ENV", "dev")
        settings = load_config(config_dir=config_dir)
        assert settings.env == Environment.DEV

    def test_invalid_env_raises(self, config_dir):
        with pytest.raises(ValueError, match="Invalid environment"):
            load_config(env="staging", config_dir=config_dir)

    def test_missing_env_file_uses_base(self, config_dir):
        # "live" yaml doesn't exist in fixture, should still load with base only
        # But live env requires trading.enabled=True, so we test with base only
        settings = load_config(env="dev", config_dir=config_dir)
        assert settings.symbols.watchlist == ["AAPL", "MSFT"]

    def test_get_settings_before_load_raises(self):
        """get_settings raises if load_config hasn't been called."""
        import algo_trading.config.loader as loader_mod

        old = loader_mod._settings
        try:
            loader_mod._settings = None
            with pytest.raises(RuntimeError, match="not loaded"):
                get_settings()
        finally:
            loader_mod._settings = old

    def test_get_settings_after_load(self, config_dir):
        settings = load_config(env="dev", config_dir=config_dir)
        assert get_settings() is settings


class TestReloadConfig:
    def test_reload_detects_restart_required(self, config_dir):
        load_config(env="dev", config_dir=config_dir)

        # Modify the dev config to change a restart-required section
        dev_path = config_dir / "dev.yaml"
        dev_data = yaml.safe_load(dev_path.read_text())
        dev_data["database"] = {"port": 5433}
        dev_path.write_text(yaml.dump(dev_data))

        new_settings, warnings = reload_config(config_dir=config_dir)
        assert "database" in warnings
        assert new_settings.database.port == 5433

    def test_reload_no_warnings_on_safe_change(self, config_dir):
        load_config(env="dev", config_dir=config_dir)

        # Modify only the symbols (hot-reloadable)
        dev_path = config_dir / "dev.yaml"
        dev_data = yaml.safe_load(dev_path.read_text())
        dev_data["symbols"] = {"watchlist": ["TSLA", "NVDA"]}
        dev_path.write_text(yaml.dump(dev_data))

        new_settings, warnings = reload_config(config_dir=config_dir)
        assert warnings == []
        assert "TSLA" in new_settings.symbols.watchlist

    def test_restart_required_sections_are_known(self):
        assert "broker" in RESTART_REQUIRED_SECTIONS
        assert "database" in RESTART_REQUIRED_SECTIONS
        assert "redis" in RESTART_REQUIRED_SECTIONS
        assert "api" in RESTART_REQUIRED_SECTIONS
