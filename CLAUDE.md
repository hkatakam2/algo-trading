# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Production-grade algorithmic trading system for US equities, designed for private/personal use. The system automates the full trading lifecycle: market data ingestion, strategy evaluation, risk-checked order execution, and monitoring/alerting. The canonical design reference is `algo-trading-system-blueprint.md`.

## Architecture

Event-driven architecture with event sourcing. The hot path (data → signal → risk check → order) is **synchronous**. Everything else (logging, notifications, reporting) is **asynchronous** via Redis Streams.

**Core components:**
- **Market Data Handler** — WebSocket connection to Alpaca, normalizes/validates data, publishes to event bus
- **Strategy Engine** — Plugin host that routes market data to Strategy implementations; strategies are pure functions (data in, signals out)
- **Risk Manager** — Called synchronously before every order; enforces position limits, daily loss limits, trade counts, kill switch
- **Order Manager** — Translates signals to orders, manages order lifecycle and position tracking
- **Execution Gateway** — Broker adapter pattern; only component that talks to broker API (Alpaca primary, IBKR secondary)
- **Event Store** — Persists all events to PostgreSQL for audit/replay
- **Notification Service** — Routes events to push (FCM), email (SendGrid), SMS (Twilio) based on priority
- **API Server** — FastAPI backend for mobile app (React Native)
- **Watchdog** — Independent health monitor (AWS Lambda) that can trigger emergency close

## Technology Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12+ (asyncio) |
| Broker | Alpaca Markets (primary), Interactive Brokers (fallback) |
| Event Bus | Redis Streams |
| Database | PostgreSQL (+ TimescaleDB for market data if needed) |
| API | FastAPI + Pydantic |
| Mobile | React Native |
| Infra | AWS (EC2 c5.large in us-east-1, RDS, ElastiCache, ALB) |
| Containers | Docker + Docker Compose |
| Monitoring | Prometheus + Grafana, structured JSON logging → Loki |
| Secrets | AWS Secrets Manager |

## Key Design Rules

- **Use `Decimal` for all prices and monetary values.** Never use float for money.
- **Strategy interface is a plugin contract:** `on_bar()`, `on_tick()`, `on_fill()`, `on_start()`, `on_stop()` — strategies return `Signal` objects and must not know about brokers, databases, or notifications.
- **Risk Manager is non-negotiable:** Every order passes through 10 risk checks synchronously before submission (time, symbol, sanity, position limit, exposure, daily loss, trade count, buying power, max order value, duplicate).
- **Broker is source of truth for positions.** On startup, always reconcile internal state with broker state. Periodic reconciliation during market hours.
- **Never deploy during market hours.** New versions go to paper trading first, then promoted to live during evenings/weekends.
- **Kill switch** must be triggerable from: mobile app, automatic risk breach, direct API call. It cancels all orders, closes all positions, disables trading.

## MVP Implementation Phases

0. **Foundation** — Docker Compose, config management, structured logging, Market Data Handler
1. **Strategy Engine** — Strategy interface, plugin host, Event Store (PostgreSQL)
2. **Order Management + Paper Trading** — Order Manager, Risk Manager, Execution Gateway, kill switch
3. **Notifications + Monitoring** — FCM, SendGrid, Twilio, Prometheus/Grafana, EOD reports
4. **Mobile App** — FastAPI backend, React Native app (dashboard, positions, kill switch)
5. **Production Deployment** — AWS infra, Watchdog, gradual ramp (start at 1/10th position size)

## Testing Approach

- **Unit tests:** Strategy logic with synthetic data, risk checks with mock states, P&L calculations
- **Integration tests:** Component interactions with test DB and Redis
- **E2E tests:** Full system against Alpaca paper trading sandbox
- **Replay tests:** Record a trading day's events, replay through system, verify deterministic output

## Domain Model (Key Types)

- `Bar` (OHLCV + symbol + timeframe), `Tick` (bid/ask + sizes), `Trade` (price + size)
- `Order` (with full lifecycle: PENDING_NEW → NEW → PARTIALLY_FILLED → FILLED/CANCELLED/REJECTED)
- `Position` (quantity, avg entry price, unrealized/realized P&L)
- `Signal` (ENTRY_LONG/SHORT, EXIT, SCALE_IN/OUT + stop_loss + take_profit + reason)
- `RiskEnvelope` (hard limits that prevent catastrophe, not tuning parameters)

## Regulatory Notes

- PDT rule: track day trades if margin account < $25k
- Wash sale rule: flag for tax reporting
- Alpaca rate limit: 200 order requests/minute
