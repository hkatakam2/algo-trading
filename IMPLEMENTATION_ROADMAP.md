# Algo Trading System — Implementation Roadmap

> Canonical reference: `algo-trading-system-blueprint.md`
> Scope: MVP (Phases 0–5). Post-MVP phases (backtesting, multi-strategy, ML, web dashboard) will be added later.

## Progress Summary

| Phase | Name | Status | Tasks |
|-------|------|--------|-------|
| 0 | Foundation | Complete | 50/50 |
| 1 | Strategy Engine | Complete | 25/25 |
| 2a | Order Management (Core) | Complete | 38/38 |
| 2b | Order Management (Execution + Wiring) | Complete | 27/27 |
| 3 | Notifications + Monitoring | Complete | 31/31 |
| 4 | Mobile App | Complete | 34/34 |
| 5 | Production Deployment | In Progress | 43/77 |
| **Total** | | | **248/282** |

---

## Phase 0: Foundation

**Goal:** Project setup, infrastructure, and the ability to receive and log live market data.
**Deliverable:** A running system that connects to Alpaca, receives live market data, and logs it.

### Epic 0.1 — Project Setup

- [x] Initialize Git repository with `.gitignore` (Python, Docker, IDE, `.env`, secrets)
- [x] Define branch strategy (main, develop, feature branches)
- [x] Create Python project structure (`src/`, `tests/`, `config/`, `scripts/`)
- [x] Set up `pyproject.toml` with dependencies (alpaca-py, redis, asyncpg, pydantic, structlog)
- [x] Set up virtual environment / dependency management (pip + venv or Poetry)
- [x] Create `Makefile` or `justfile` with common commands (run, test, lint, format)
- [x] Set up linting and formatting (ruff, black, mypy)
- [x] Set up pre-commit hooks (lint, format, type check)

### Epic 0.2 — Docker & Local Infrastructure

- [x] Create `Dockerfile` for trading engine service
- [x] Create `docker-compose.yml` with services: trading-engine, postgres, redis
- [x] Configure PostgreSQL with initial schema (events table, indexes)
- [x] Configure Redis for Streams usage
- [x] Verify all services start and communicate locally
- [x] Add health check endpoints for each service

### Epic 0.3 — Configuration Management

- [x] Design config schema (YAML) for: symbols, strategy params, risk limits, broker credentials reference, logging
- [x] Implement config loader with environment-specific overrides (dev, paper, live)
- [x] Implement config validation using Pydantic models
- [x] Support hot-reload or document restart-required changes
- [x] Implement market holiday calendar and half-day (early close) calendar

### Epic 0.4 — Structured Logging

- [x] Set up structured JSON logging (structlog or python-json-logger)
- [x] Implement correlation ID generation and propagation
- [x] Define log levels and categories (DATA, STRATEGY, ORDER, RISK, SYSTEM)
- [x] Add log rotation configuration
- [x] Verify logs are queryable with `jq`

### Epic 0.5 — Domain Models (Shared)

- [x] Define `Bar` Pydantic model (symbol, timestamp, OHLCV, timeframe — all prices as `Decimal`)
- [x] Define `Tick` / `Quote` Pydantic model (bid, ask, sizes — `Decimal`)
- [x] Define `Trade` Pydantic model (price, size, exchange — `Decimal`)
- [x] Define base `Event` model with common fields (id, type, timestamp, source, payload)

### Epic 0.6 — Event Bus Abstraction

- [x] Define `EventBus` interface (publish, subscribe, acknowledge)
- [x] Implement Redis Streams backend for EventBus
- [x] Implement consumer group management for reliable delivery
- [x] Handle Redis connection failures gracefully (log to file as fallback)

### Epic 0.7 — Market Data Handler

- [x] Set up Alpaca paper trading account and obtain API keys
- [x] Implement WebSocket connection to Alpaca data stream
- [x] Implement subscription management (subscribe/unsubscribe symbols)
- [x] Implement data normalization: raw Alpaca messages → internal `Bar` model
- [x] Implement data normalization: raw Alpaca messages → internal `Tick`/`Quote` model
- [x] Implement data validation (reject negative prices, future timestamps, missing fields)
- [x] Implement exponential backoff reconnection on WebSocket disconnect
- [x] Implement gap detection: query REST API for missed bars after reconnect
- [x] Implement stale data detection (no data for symbol in N seconds → `DataStale` event)
- [x] Publish normalized events to Redis Streams (event bus)
- [x] Implement heartbeat tracking per symbol
- [x] Implement trading halt detection and propagation (publish `TradingHalt`/`TradingResume` events)
- [x] Verify system clock sync (NTP) and compare with broker server time during startup

### Epic 0.8 — Phase 0 Testing

- [x] Unit tests for data normalization (valid data, edge cases)
- [x] Unit tests for data validation (malformed data rejection)
- [x] Unit tests for config loading and validation
- [x] Integration test: WebSocket connect → receive bar → publish to Redis
- [x] Run end-to-end smoke test: boot → connect to Alpaca paper → receive live data → events in Redis → structured JSON logs

---

## Phase 1: Strategy Engine + Event Store

**Goal:** Strategy runs on live data and produces signals (no trading yet).
**Deliverable:** System produces and persists signals in real-time. Queryable from the database.

### Epic 1.1 — Strategy Interface (Plugin Contract)

- [x] Define `Strategy` abstract base class with methods: `on_bar()`, `on_tick()`, `on_fill()`, `on_start()`, `on_stop()`
- [x] Define `Signal` Pydantic model (type enum: ENTRY_LONG/SHORT, EXIT, SCALE_IN/OUT; symbol, quantity, price, stop_loss, take_profit, reason, urgency, metadata)
- [x] Define `StrategyConfig` model (name, symbols, parameters dict, timeframe)
- [x] Define `StrategyContext` (passed to `on_start` — config, historical warmup data, current positions)
- [x] Document the plugin contract and rules (pure functions, no broker/DB access)

### Epic 1.2 — Strategy Engine (Plugin Host)

- [x] Implement strategy loader: discover and instantiate strategy plugins from config
- [x] Implement data routing: subscribe to Redis Streams, route `Bar`/`Tick` events to appropriate strategies based on symbol
- [x] Implement `on_start()` lifecycle: provide warmup data (historical bars) and portfolio state
- [x] Implement `on_stop()` lifecycle: clean shutdown on market close or system stop
- [x] Implement `on_fill()` routing: forward fill events to the originating strategy
- [x] Implement strategy state serialization (save/restore on restart)
- [x] Log strategy state changes for debugging/replay

### Epic 1.3 — First Strategy Implementation

- [x] Implement a simple strategy (e.g., SMA crossover or mean reversion) as a plugin
- [x] Make strategy parameters configurable via YAML config
- [x] Validate strategy produces expected signals on known historical data

### Epic 1.4 — Event Store (PostgreSQL)

- [x] Create `events` table schema (id, event_type, timestamp, source, payload JSONB, strategy_id, symbol)
- [x] Create indexes: (event_type, timestamp), (symbol, timestamp), (strategy_id, timestamp)
- [x] Implement async event writer: subscribe to Redis Streams → persist to PostgreSQL
- [x] Implement event replay: query events by time range, type, symbol
- [x] Plan table partitioning strategy (by month) for future scalability
- [x] Implement fallback: write events to local file if PostgreSQL is unreachable

### Epic 1.5 — Phase 1 Testing

- [x] Unit tests for strategy logic (SMA crossover) with synthetic bar sequences
- [x] Unit tests for signal generation edge cases (exactly at threshold, just above/below)
- [x] Integration test: bar event → strategy engine → signal emitted → persisted to DB
- [x] Integration test: event store write and replay round-trip

---

## Phase 2a: Order Management (Core)

**Goal:** Core order, risk, and kill switch logic — tested in isolation before broker integration.
**Milestone:** All order domain models defined, risk checks pass unit tests, kill switch logic verified.

### Epic 2.1 — Order Domain Models

- [x] Define `Order` Pydantic model (id, broker_id, symbol, side, type, quantity, limit_price, stop_price, TIF, status enum, filled_qty, avg_fill_price, strategy_id, parent_order_id, tags)
- [x] Define `OrderStatus` enum (PENDING_NEW, NEW, PARTIALLY_FILLED, FILLED, PENDING_CANCEL, CANCELLED, REJECTED, EXPIRED)
- [x] Define `Position` Pydantic model (symbol, quantity, avg_entry_price, current_price, unrealized_pnl, realized_pnl, strategy_id)
- [x] Define `AccountInfo` model (equity, buying_power, cash, positions_value)
- [x] Define `RiskEnvelope` model (all 10 risk limit fields from blueprint §5.5)

### Epic 2.2 — Order Manager (Completed)

- [x] Implement signal-to-order translation (Signal → Order with correct type, size, price, TIF)
- [x] Implement order lifecycle state machine (PENDING_NEW → NEW → FILLED/CANCELLED/REJECTED)
- [x] Implement partial fill handling (update filled_qty, check completion)
- [x] Implement bracket order support (entry + stop-loss + take-profit as linked orders)
- [x] Implement OCO (One-Cancels-Other) logic for bracket orders
- [x] Implement internal order book (track all open orders)
- [x] Implement position tracker (update positions on fills, calculate P&L)
- [x] Implement P&L calculation: unrealized (mark-to-market) and realized (on fill)
- [x] Use `Decimal` for all monetary calculations — zero floating point
- [x] Implement position sizing module (fixed fractional method, configurable risk-per-trade percentage)
- [x] Implement slippage tracking (record intended price from signal, compare with actual fill price)
- [x] Generate unique `client_order_id` for each order to prevent broker-side duplicates

### Epic 2.3 — Risk Manager

- [x] Implement risk manager framework (receive proposed order + portfolio state → approve/reject with reason)
- [x] Implement Check 1: Time check (market open? within configured trading window?)
- [x] Implement Check 2: Symbol check (allowed list? currently halted?)
- [x] Implement Check 3: Order sanity check (positive quantity? limit price within % of market?)
- [x] Implement Check 4: Position limit check (would exceed max position size per symbol?)
- [x] Implement Check 5: Portfolio exposure check (would exceed max total exposure?)
- [x] Implement Check 6: Daily loss check (realized + unrealized P&L below daily loss limit?)
- [x] Implement Check 7: Trade count check (exceeded max trades per day?)
- [x] Implement Check 8: Buying power check (sufficient cash/margin?)
- [x] Implement Check 9: Max order value check (single order dollar value within limit?)
- [x] Implement Check 10: Duplicate order check (identical order sent in last N seconds?)
- [x] Implement risk check pipeline (run all checks in sequence, short-circuit on first rejection)
- [x] Log every risk decision (approved/rejected with all check values)

### Epic 2.4 — Kill Switch

- [x] Implement kill switch function: cancel all open orders
- [x] Implement kill switch function: close all positions with market orders
- [x] Implement kill switch function: disable all new order submission
- [x] Implement kill switch function: send emergency alert
- [x] Implement kill switch trigger: automatic (daily loss circuit breaker at -5%)
- [x] Implement kill switch trigger: API endpoint (for mobile app / direct call)
- [x] Implement safe mode: after kill switch, system monitors but does not trade
- [x] Implement re-enable trading (explicit action required to exit safe mode)

---

## Phase 2b: Order Management (Execution + Wiring)

**Goal:** Full trading loop in Alpaca paper trading environment.
**Milestone:** Signals lead to correct orders, fills are tracked, positions are accurate, risk limits enforced.

### Epic 2.5 — Execution Gateway

- [x] Define `BrokerAdapter` abstract interface (connect, disconnect, get_account, get_positions, submit_order, cancel_order, get_order_status, subscribe_order_updates)
- [x] Implement `AlpacaAdapter` using alpaca-py SDK
- [x] Implement order submission (translate internal Order → Alpaca API call)
- [x] Implement order cancellation
- [x] Implement order status polling (fallback for missed WebSocket updates)
- [x] Implement order update WebSocket subscription (real-time fill/cancel/reject events)
- [x] Implement rate limiter (track and respect Alpaca's 200 requests/minute limit)
- [x] Implement circuit breaker: after 3 consecutive broker API errors, stop sending orders and alert

### Epic 2.6 — Position Reconciliation

- [x] Implement startup reconciliation: query broker for positions → compare with internal state → alert on discrepancy
- [x] Implement periodic reconciliation (every hour during market hours)
- [x] Implement end-of-day reconciliation (final check after market close)
- [x] Define discrepancy handling policy (alert, and optionally trigger kill switch)

### Epic 2.7 — System Wiring (Hot Path)

- [x] Wire the synchronous hot path: Market Data → Strategy Engine → Signal → Risk Manager → Order Manager → Execution Gateway
- [x] Wire fill events back: Execution Gateway → Order Manager → Strategy Engine (on_fill)
- [x] Wire asynchronous path: all events → Event Store (persist)
- [x] Implement boot sequence: authenticate → reconcile → subscribe data → start strategies
- [x] Set up task scheduler (APScheduler) for pre-market boot, post-market shutdown, and periodic reconciliation
- [x] Implement hot-path fallback if Redis is unavailable (direct in-process event routing)

### Epic 2.8 — Phase 2 Testing

- [x] Unit tests: each of the 10 risk checks individually (approve and reject cases)
- [x] Unit tests: kill switch cancels orders, closes positions, disables trading
- [x] Unit tests: order lifecycle state transitions
- [x] Unit tests: position tracking after series of buys/sells/partial fills
- [x] Unit tests: P&L calculation accuracy with `Decimal`
- [x] Integration test: signal → risk check → order → fill → position update (full loop)
- [x] Integration test: reconciliation detects deliberate discrepancy
- [x] E2E: run full system against Alpaca paper trading for 1+ trading day
- [x] E2E: verify paper trading results match expected behavior

---

## Phase 3: Notifications + Monitoring

**Goal:** Real-time awareness of system activity at all times.
**Deliverable:** Push notifications on trades, daily email report, Grafana dashboard with key metrics.

### Epic 3.1 — Notification Service

- [x] Define notification routing rules (event type + priority → channels)
- [x] Implement push notification sender (Firebase Cloud Messaging / FCM)
- [x] Implement email sender (SendGrid API)
- [x] Implement SMS sender (Twilio API)
- [x] Implement notification router: subscribe to event bus → apply rules → dispatch to channels
- [x] Implement notification rate limiting (batch fills if > N per minute; never batch critical alerts)
- [x] Implement notification priority levels: LOW, NORMAL, HIGH, CRITICAL
- [x] Configure notification rules per blueprint §10.3 (fill → push; daily loss approaching → push+SMS; kill switch → push+SMS+email; EOD → email)

### Epic 3.2 — Prometheus Metrics

- [x] Instrument: order count (submitted, filled, rejected, cancelled)
- [x] Instrument: P&L (realized, unrealized, daily total)
- [x] Instrument: latency histograms (data-to-signal, signal-to-order, order-to-fill)
- [x] Instrument: error counts by category (data, broker, system)
- [x] Instrument: active positions count, total exposure
- [x] Expose `/metrics` endpoint for Prometheus scraping

### Epic 3.3 — Grafana Dashboard

- [x] Set up Prometheus container in Docker Compose
- [x] Set up Grafana container in Docker Compose
- [x] Add Loki container to Docker Compose for structured log aggregation
- [x] Create trading dashboard: P&L chart, position count, exposure, order flow
- [x] Create system health dashboard: latency, error rates, connectivity status, uptime
- [x] Configure Grafana alerts for anomalies (latency spike, error rate threshold)

### Epic 3.4 — End-of-Day Report

- [x] Implement EOD report generator: query day's events from Event Store
- [x] Generate executive summary (total P&L, trade count, win rate, avg win/loss, largest win/loss)
- [x] Generate trade detail table (entry/exit time, symbol, side, qty, prices, P&L, slippage, fees)
- [x] Generate risk metrics section (max intraday drawdown, max exposure, risk limit near-misses)
- [x] Generate system health section (uptime, data gaps, order rejections, error count)
- [x] Format as HTML email + CSV attachment
- [x] Schedule EOD report to run after market close (4:15 PM ET)

### Epic 3.5 — Phase 3 Testing

- [x] Unit tests: notification routing rules
- [x] Unit tests: EOD report calculations
- [x] Integration test: event triggers correct notification channel
- [x] Verify Grafana dashboards display data correctly with sample metrics

---

## Phase 4: Mobile App

**Goal:** Monitor and intervene from your phone.
**Deliverable:** Mobile app shows positions/P&L, can close positions and activate kill switch.

### Epic 4.1 — FastAPI Backend

- [x] Set up FastAPI project structure with Pydantic request/response models
- [x] Implement JWT authentication (short-lived access tokens + refresh tokens)
- [x] Implement MFA verification endpoint (TOTP for kill switch actions)
- [x] Implement endpoint: `GET /account` — account value, buying power, daily P&L
- [x] Implement endpoint: `GET /positions` — all open positions with P&L
- [x] Implement endpoint: `GET /orders` — active orders with status
- [x] Implement endpoint: `GET /trades` — today's completed trades
- [x] Implement endpoint: `POST /orders/{id}/cancel` — cancel specific order
- [x] Implement endpoint: `POST /positions/{symbol}/close` — close specific position
- [x] Implement endpoint: `POST /kill-switch` — activate kill switch (requires MFA)
- [x] Implement endpoint: `POST /kill-switch/reset` — re-enable trading (requires MFA)
- [x] Implement endpoint: `GET /system/status` — system health (GREEN/YELLOW/RED)
- [x] Implement WebSocket endpoint for real-time position/P&L updates
- [x] Add request validation, error handling, and rate limiting
- [x] Generate OpenAPI docs automatically

### Epic 4.2 — React Native Mobile App

- [x] Set up React Native project with Expo (iOS + Android)
- [x] Implement secure storage for auth tokens (Keychain / Keystore)
- [x] Implement login screen with biometric authentication
- [x] Implement Dashboard screen: account value, buying power, daily P&L, system status indicator
- [x] Implement Positions screen: list with entry price, current price, unrealized P&L, "Close" button per position
- [x] Implement Orders screen: active orders with cancel button
- [x] Implement Trade Log screen: today's trades, historical search
- [x] Implement Kill Switch screen: prominent red button, MFA confirmation dialog
- [x] Implement "Close All Positions" button on Positions screen
- [x] Integrate FCM for push notifications
- [x] Implement direct-to-Alpaca fallback (separate read-only API key, stored securely, for when server is unreachable)

### Epic 4.3 — API Deployment

- [x] Add FastAPI service to Docker Compose
- [x] Configure TLS termination (via reverse proxy or ALB in production)
- [x] Load test API endpoints under simulated mobile app usage

### Epic 4.4 — Phase 4 Testing

- [x] Unit tests: all API endpoint logic
- [x] Unit tests: JWT auth flow (token generation, refresh, expiry)
- [x] Integration test: mobile app → API → kill switch → system enters safe mode
- [x] Integration test: close position from API → order submitted → position closed
- [x] Manual test: full app flow on physical device (iOS and/or Android)

---

## Phase 5: Production Deployment

**Goal:** Go live with real money, cautiously.
**Deliverable:** Live trading system on AWS with full monitoring, alerting, watchdog, and intervention capability.

> **Recommended approach:**
> 1. Build all application code now — watchdog, secrets abstraction, CI pipeline, regulatory logic
> 2. Use Docker Compose as your "production" environment locally — it already mirrors the real architecture (Postgres, Redis, app containers)
> 3. Write infrastructure as code (Terraform) — you can write and validate the IaC templates without an AWS account (`terraform validate`, or just have the files ready)
> 4. When you create an AWS account — apply the IaC, flip the secrets provider, push images to ECR, and you're live

---

### Step 1: Build Locally (No AWS Account Needed)

#### Epic 5.2 — Secrets Abstraction

- [x] Define `SecretsProvider` interface (abstract base class) with `get_secret(key)` method
- [x] Implement `LocalSecretsProvider` — reads secrets from `.env` file or environment variables
- [x] Implement `AWSSecretsProvider` (stubbed) — reads secrets from AWS Secrets Manager (code ready, untested until AWS)
- [x] Configure provider selection via config: `secrets.provider: local | aws`
- [x] Store separate API key scopes: trading engine (full), mobile app (read+close), watchdog (read+emergency close)
- [ ] Enable 2FA on GitHub and Alpaca accounts

#### Epic 5.3 — Watchdog Service

- [x] Implement watchdog as standalone Python module (deployable later as AWS Lambda or separate container)
- [x] Watchdog pings trading engine health endpoint every 1 minute during market hours
- [x] After 3 consecutive failures: send SMS + push emergency alert via notification service
- [x] After 3 consecutive failures: optionally call Alpaca API directly to cancel orders and close positions
- [x] After 3 consecutive failures: optionally trigger container restart (Docker) or EC2 auto-restart (AWS)
- [x] Watchdog uses its own Alpaca API key (separate from trading engine)
- [x] Add watchdog to Docker Compose for local testing
- [x] Write unit tests: health check logic, failure counting, alert thresholds
- [x] Integration test: simulate engine failure in Docker Compose, verify watchdog detects and alerts

#### Epic 5.4 — CI/CD Pipeline (GitHub Actions — Free)

- [x] Set up GitHub Actions workflow: lint (ruff), type check (mypy), unit tests on push
- [x] Set up GitHub Actions workflow: integration tests on push (with Docker Compose services)
- [x] Build Docker images on merge to main (push to registry deferred until AWS/ECR)
- [x] Enforce rule: no deployments during market hours (pipeline guard check)
- [x] Tag every build with Git commit SHA
- [x] Configure dependency vulnerability scanning (Dependabot or Snyk)
- [x] Add manual approval gate step (ready for live deploy workflow later)

#### Epic 5.7 — Regulatory & Operational Logic

- [x] Implement PDT tracking: count day trades, warn if margin account < $25k
- [x] Implement wash sale flagging for tax reporting
- [x] Subscribe to corporate action events (splits, dividends) and handle position/data adjustments
- [x] Export trade records in tax-ready format (CSV: date, symbol, action, qty, price, fees, proceeds, cost basis)
- [x] Document emergency procedures (system down, unauthorized trades, security breach)
- [x] Write unit tests for PDT tracking, wash sale detection, and tax export

#### Epic 5.1a — Infrastructure as Code (Terraform — No AWS Account Needed)

- [x] Set up Terraform project structure (`infra/` directory with modules)
- [x] Write VPC module: public and private subnets in us-east-1, NAT Gateway
- [x] Write compute module: EC2 instance (c5.large) in private subnet
- [x] Write database module: RDS PostgreSQL (db.t3.medium, Multi-AZ) in private subnet
- [x] Write cache module: ElastiCache Redis (cache.t3.micro) in private subnet
- [x] Write load balancer module: ALB in public subnet for mobile API
- [x] Write security module: security groups (strict: only necessary ports/IPs)
- [x] Write IAM module: EC2 role (least privilege: Secrets Manager read, S3 write, CloudWatch write)
- [x] Write S3 module: log archives and backups bucket (encrypted)
- [x] Write Lambda module: watchdog function deployment
- [x] Validate all Terraform with `terraform validate` and `terraform fmt`
- [x] Add Terraform linting to CI pipeline (tflint)

#### Epic 5.5a — Monitoring & Alerting (Local)

- [x] Verify Prometheus + Grafana dashboards work against Docker Compose stack
- [x] Set up Grafana Loki for centralized log aggregation in Docker Compose
- [x] Create alerting rules in Grafana: error rate, latency, risk breaches

---

### Step 2: Deploy to AWS (After Creating AWS Account)

#### Epic 5.1b — Apply AWS Infrastructure

- [ ] Create AWS account and enable 2FA
- [ ] Run `terraform apply` to provision all infrastructure
- [ ] Verify all resources created correctly (VPC, EC2, RDS, ElastiCache, ALB, S3)
- [x] Disable password-based SSH; key-based only on EC2

#### Epic 5.2b — Secrets & Security (AWS)

- [x] Store Alpaca live API keys in AWS Secrets Manager
- [x] Store watchdog's own Alpaca API key in Secrets Manager (separate from trading engine)
- [x] Switch secrets provider config from `local` to `aws`
- [x] Enable RDS encryption at rest
- [x] Enable ElastiCache in-transit encryption
- [x] Configure TLS 1.3 on ALB

#### Epic 5.4b — CI/CD Pipeline (AWS Deployment)

- [ ] Push Docker images to AWS ECR on merge to main
- [ ] Auto-deploy to paper trading environment on merge to main
- [ ] Wire up manual approval gate for live deployments

#### Epic 5.5b — Monitoring & Alerting (AWS)

- [ ] Configure CloudWatch alarms: EC2 health, CPU > 80%, disk > 80%, memory
- [ ] Configure CloudWatch alarm: application error rate threshold
- [ ] Ship JSON logs to CloudWatch Logs (or Grafana Loki on EC2)
- [ ] Set up backup schedule: daily RDS snapshots, S3 lifecycle policies

#### Epic 5.3b — Deploy Watchdog to AWS

- [ ] Deploy watchdog as AWS Lambda in us-west-2 (or separate lightweight EC2)
- [ ] Configure watchdog to read its API key from Secrets Manager
- [ ] Verify watchdog can reach trading engine health endpoint through ALB
- [ ] Test watchdog detects simulated engine failure and triggers alerts + emergency close

#### Epic 5.6 — Go-Live Checklist

- [ ] Paper traded for at least 2 full weeks with zero bugs
- [ ] All 10 risk limits individually tested (tripped and verified)
- [ ] Kill switch tested: manual (from app) and automatic (from risk breach)
- [ ] Reconciliation passes at end-of-day in paper mode
- [ ] Pre-market boot sequence completes without intervention
- [ ] Post-market shutdown and EOD report works
- [ ] Mobile app connects, displays data, closes positions, triggers kill switch
- [ ] Watchdog detects simulated engine failure and alerts
- [ ] RDS Multi-AZ failover tested
- [ ] Database backup and restore tested
- [ ] Start with 1/10th intended position sizes for first week
- [ ] Verify: fills match expectations, P&L accurate, notifications work, reconciliation passes
- [ ] Gradually increase position sizes over 2–4 weeks

---

## Legend

- `[ ]` — Not started
- `[x]` — Completed
- `[~]` — In progress (change to `[x]` when done)

Update the **Progress Summary** table at the top as you complete tasks.
