# Algo Trading

Production-grade algorithmic trading system for US equities. Automates the full trading lifecycle: market data ingestion, strategy evaluation, risk-checked order execution, and monitoring/alerting.

## Architecture

Event-driven architecture with event sourcing. The hot path (data -> signal -> risk check -> order) is synchronous. Everything else (logging, notifications, reporting) is asynchronous via Redis Streams.

```
Market Data (Alpaca WS)
       |
  Strategy Engine  (plugin-based, pure functions)
       |
  Risk Manager     (10 synchronous checks)
       |
  Order Manager    (lifecycle tracking)
       |
  Execution Gateway (broker adapter)
       |
  Alpaca / IBKR
```

### Core Components

| Component | Description |
|---|---|
| **Market Data Handler** | WebSocket connection to Alpaca, normalizes/validates data, publishes to event bus |
| **Strategy Engine** | Plugin host that routes market data to strategy implementations |
| **Risk Manager** | Enforces position limits, daily loss limits, trade counts, kill switch |
| **Order Manager** | Translates signals to orders, manages order lifecycle and position tracking |
| **Execution Gateway** | Broker adapter — only component that talks to broker API |
| **Event Store** | Persists all events to PostgreSQL for audit/replay |
| **Notification Service** | Routes events to push (FCM), email (SendGrid), SMS (Twilio) |
| **API Server** | FastAPI backend for mobile app |
| **Watchdog** | Independent health monitor (AWS Lambda) that can trigger emergency close |

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12+ (asyncio) |
| Broker | Alpaca Markets (primary), Interactive Brokers (fallback) |
| Event Bus | Redis Streams |
| Database | PostgreSQL |
| API | FastAPI + Pydantic |
| Mobile | React Native (Expo) |
| Infra | AWS (EC2, RDS, ElastiCache, ALB) |
| Containers | Docker + Docker Compose |
| Monitoring | Prometheus + Grafana, structured JSON logging via Loki |

## Prerequisites

- Python 3.12+
- Docker & Docker Compose
- PostgreSQL
- Redis
- An [Alpaca Markets](https://alpaca.markets/) account (paper or live)

## Getting Started

```bash
# Clone the repository
git clone https://github.com/hkatakam2/algo-trading.git
cd algo-trading

# Create virtual environment and install dependencies
make install-dev

# Copy and configure environment variables
cp .env.example .env  # Edit with your Alpaca API keys and DB credentials

# Start infrastructure (Postgres, Redis)
make docker-up

# Run the trading engine (paper mode)
make run
```

## Development

```bash
make lint          # Run ruff linter
make format        # Run black formatter
make type-check    # Run mypy type checker
```

## Testing

```bash
make test              # Run all tests
make test-unit         # Unit tests only
make test-integration  # Integration tests (requires Docker)
make test-e2e          # E2E tests (requires Alpaca paper account)
```

## Docker

```bash
make docker-build   # Build Docker images
make docker-up      # Start all services (detached)
make docker-down    # Stop and remove all services
make docker-logs    # Tail logs from all services
```

## Project Structure

```
src/algo_trading/
  api/            # FastAPI backend
  config/         # Configuration management
  event_bus/      # Redis Streams event bus
  event_store/    # PostgreSQL event sourcing
  execution/      # Broker execution gateway
  market_data/    # WebSocket market data handler
  metrics/        # Prometheus metrics
  notification/   # Push, email, SMS notifications
  order/          # Order manager and lifecycle
  regulatory/     # PDT and wash sale tracking
  reports/        # EOD reporting
  risk/           # Risk manager (10 pre-order checks)
  strategy/       # Strategy engine and plugin interface
  system/         # System orchestration
  watchdog/       # Health monitoring
```

## Key Design Decisions

- **`Decimal` everywhere** — all prices and monetary values use `Decimal`, never `float`.
- **Strategies are pure functions** — they receive data and return `Signal` objects. No knowledge of brokers, databases, or notifications.
- **Risk is non-negotiable** — every order passes through 10 synchronous risk checks before submission.
- **Broker is source of truth** — positions are reconciled with the broker on startup and periodically during market hours.
- **Kill switch** — triggerable from the mobile app, automatic risk breach, or direct API call. Cancels all orders, closes all positions, disables trading.

## License

Private — not licensed for redistribution.
