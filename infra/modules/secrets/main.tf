terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

# --- Trading Engine Secrets ---
# Stores Alpaca live API credentials for the core trading engine.
# After apply, populate via:
#   aws secretsmanager put-secret-value --secret-id algo-trading/trading-engine \
#     --secret-string '{"ALPACA_API_KEY":"...","ALPACA_API_SECRET":"..."}'

resource "aws_secretsmanager_secret" "trading_engine" {
  name        = "${var.secret_prefix}/trading-engine"
  description = "Alpaca live API credentials for the trading engine"

  recovery_window_in_days = 7

  tags = {
    Name      = "${var.name_prefix}-trading-engine-secret"
    Component = "trading-engine"
  }
}

# --- Watchdog Secrets ---
# Separate API key for the watchdog with restricted permissions
# (read positions + emergency close only).
# After apply, populate via:
#   aws secretsmanager put-secret-value --secret-id algo-trading/watchdog \
#     --secret-string '{"ALPACA_WATCHDOG_API_KEY":"...","ALPACA_WATCHDOG_API_SECRET":"..."}'

resource "aws_secretsmanager_secret" "watchdog" {
  name        = "${var.secret_prefix}/watchdog"
  description = "Alpaca API credentials for the watchdog (emergency close only)"

  recovery_window_in_days = 7

  tags = {
    Name      = "${var.name_prefix}-watchdog-secret"
    Component = "watchdog"
  }
}
