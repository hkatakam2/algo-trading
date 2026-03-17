# Algorithmic Trading System — Complete Technical Deep Dive

## How This System Was Built: A Step-by-Step Guide for Beginners

This document explains every technical decision, trade-off, and implementation detail of this algorithmic trading system. It is written so that someone with no prior knowledge of trading systems can understand not just *what* was built, but *why* each decision was made.

---

## Table of Contents

1. [What Is This Project?](#1-what-is-this-project)
2. [The Core Problem: Why Is This Hard?](#2-the-core-problem)
3. [Architecture: How the System Is Designed](#3-architecture)
4. [Technology Stack: What We Chose and Why](#4-technology-stack)
5. [Project Structure and Organization](#5-project-structure)
6. [Phase 0: Foundation — Setting Up the Base](#6-phase-0-foundation)
7. [Phase 1: Strategy Engine — Making Trading Decisions](#7-phase-1-strategy-engine)
8. [Phase 2a: Order Management — Turning Decisions Into Orders](#8-phase-2a-order-management)
9. [Phase 2b: Execution and Wiring — Connecting to the Broker](#9-phase-2b-execution-and-wiring)
10. [Phase 3: Notifications and Monitoring — Knowing What's Happening](#10-phase-3-notifications-and-monitoring)
11. [Phase 4: Mobile App — Control From Your Phone](#11-phase-4-mobile-app)
12. [Phase 5: Production Deployment — Going Live](#12-phase-5-production-deployment)
13. [Testing Strategy: How We Verify Correctness](#13-testing-strategy)
14. [Key Algorithms and Data Structures](#14-key-algorithms)
15. [Error Handling and Resilience Patterns](#15-error-handling)
16. [Security Architecture](#16-security)
17. [Trade-offs and Design Decisions Summary](#17-trade-offs)
18. [How to Explain This Project to Someone](#18-how-to-explain)

---

## 1. What Is This Project? {#1-what-is-this-project}

This is a **production-grade algorithmic trading system** for US equities (stocks). It automates the entire trading lifecycle:

1. **Receive live market data** (stock prices, in real-time)
2. **Evaluate trading strategies** (decide when to buy or sell)
3. **Check risk limits** (make sure we don't lose too much money)
4. **Place orders** with a broker (actually buy/sell stocks)
5. **Track positions and P&L** (know what we own and how much we've made/lost)
6. **Send notifications** (get alerts on your phone)
7. **Provide mobile control** (monitor and intervene from an app)

**Key distinction:** This is NOT a web application. It is a **real-time, mission-critical financial system**. A bug in a web app might show the wrong image. A bug in a trading system can lose real money in seconds. This reality drives every design decision.

### The Three Laws That Guide This System

1. **The market is hostile.** It will gap, halt, send bad data, and behave in ways your backtest never predicted. The system must degrade gracefully, never catastrophically.
2. **Bugs cost real money instantly.** Knight Capital lost $460 million in 45 minutes due to a software bug. Our testing and safety must reflect this.
3. **You are the weakest link.** The system must protect you from panic decisions, but you must be able to override it in emergencies.

---

## 2. The Core Problem: Why Is This Hard? {#2-the-core-problem}

### Think in Event Streams, Not Requests

Web developers think in HTTP requests: a user clicks a button, the server processes it, sends a response. Trading systems think in **continuous event streams**. The market is constantly emitting events — price ticks, trade executions, order book updates — and our system must listen, evaluate, and react in real-time.

This is why we use an **event-driven architecture**. Everything that happens is modeled as an event. This enables:
- **Logging** — every decision is recorded
- **Replay** — we can replay a trading day to verify behavior
- **Debugging** — we can trace exactly what happened and why
- **Auditing** — regulators and tax authorities can see every trade

### The Six Concerns

The system separates into six distinct responsibilities:

| Concern | What It Does | Why Separate |
|---------|-------------|--------------|
| **Data Ingestion** | Gets market data in, normalized and validated | Has its own failure modes (WebSocket drops, bad data) |
| **Signal Generation** | Strategy logic — decides what to do | Must be isolated and testable without a broker |
| **Order Management** | Decides how to execute and tracks every order | Complex state machine with lifecycle management |
| **Risk Management** | Can veto anything the strategy wants to do | Non-negotiable safety layer |
| **Execution** | Communicates with the broker | Broker APIs are unreliable and rate-limited |
| **Observation** | Monitoring, reporting, alerting | Must not slow down the trading hot path |

---

## 3. Architecture: How the System Is Designed {#3-architecture}

### The Two-Path Design

The most important architectural decision is the **two-path design**:

```
HOT PATH (synchronous, <1ms target):
  Market Data → Strategy Engine → Signal → Risk Manager → Order Manager → Broker

ASYNC PATH (asynchronous, via Redis Streams):
  All Events → Event Store (PostgreSQL)
             → Notification Service (push/email/SMS)
             → Metrics Collector (Prometheus)
             → EOD Report Generator
```

**Why two paths?**

- **Trade-off: Speed vs. Durability.** The hot path must be fast — when the strategy says "buy now," we can't wait for a database write. But we also need durability — every event must be persisted for audit. Solution: do both, but don't make one wait for the other.
- The hot path uses **in-process (in-memory) event routing** — function calls within the same Python process, no network hops.
- The async path uses **Redis Streams** — a durable message queue that consumers read at their own pace.
- The `HotPathEventBus` class fans out every event to both paths simultaneously.

### Event-Driven Architecture with Event Sourcing

**What is event sourcing?** Instead of storing just the current state (e.g., "I own 100 shares of AAPL"), we store every event that led to that state (e.g., "bought 50 at $150, bought 50 more at $155"). This means:
- We can reconstruct any past state by replaying events
- We have a complete audit trail
- We can debug by replaying the exact sequence of events

**What are Redis Streams?** Redis Streams is a data structure built into Redis (an in-memory database) that works like a durable message queue. Producers add messages, and consumer groups read them with at-least-once delivery guarantees. If a consumer crashes, the message stays until acknowledged.

### Component Interaction Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                        TRADING ENGINE                            │
│                                                                  │
│  ┌──────────────┐   ┌──────────────┐   ┌──────────────┐        │
│  │  Market Data  │──▶│   Strategy   │──▶│    Order     │        │
│  │   Handler     │   │   Engine     │   │   Manager    │        │
│  └──────┬───────┘   └──────────────┘   └──────┬───────┘        │
│         │                                      │                │
│         │           ┌──────────────┐           │                │
│         │           │     Risk     │◀──────────┤                │
│         │           │   Manager    │           │                │
│         │           └──────────────┘           ▼                │
│         │                              ┌──────────────┐         │
│         │                              │   Execution   │        │
│         │                              │    Gateway    │        │
│         │                              └──────┬───────┘         │
│         │                                     │                 │
│  ┌──────▼─────────────────────────────────────▼────────┐        │
│  │              Event Bus (Redis Streams)                │       │
│  └──────┬────────────────────┬────────────────┬────────┘        │
│         │                    │                │                  │
│  ┌──────▼───────┐   ┌───────▼──────┐  ┌──────▼───────┐         │
│  │  Event Store  │   │ Notification │  │   Metrics    │         │
│  │  (PostgreSQL) │   │   Service    │  │  (Prometheus)│         │
│  └──────────────┘   └──────────────┘  └──────────────┘         │
│                                                                  │
│  ┌──────────────┐   ┌──────────────┐                            │
│  │  API Server   │   │  Scheduler   │                           │
│  │  (FastAPI)    │   │  (APScheduler)│                          │
│  └──────────────┘   └──────────────┘                            │
└─────────────────────────────────────────────────────────────────┘
         │                    │                    │
         ▼                    ▼                    ▼
   ┌───────────┐       ┌───────────┐        ┌───────────┐
   │  Alpaca   │       │  Mobile   │        │  Email /  │
   │  Broker   │       │   App     │        │  SMS      │
   └───────────┘       └───────────┘        └───────────┘
```

---

## 4. Technology Stack: What We Chose and Why {#4-technology-stack}

### Language: Python 3.12+ with asyncio

| Decision | Reasoning |
|----------|-----------|
| **Python** | Rich ecosystem for finance (alpaca-py SDK, pandas, numpy). Fast enough for our latency target (<200ms). We're not doing high-frequency trading (HFT) where nanoseconds matter. |
| **asyncio** | Non-blocking I/O for handling WebSocket connections, database writes, and HTTP requests concurrently without threads. |
| **Trade-off** | Python is slower than C++/Rust/Java. But we chose developer productivity and ecosystem over raw speed. Our latency target is <200ms, not <1μs. |

### Broker: Alpaca Markets (Primary)

| Decision | Reasoning |
|----------|-----------|
| **Alpaca** | Commission-free trading, excellent REST + WebSocket API, dedicated paper trading environment, Python SDK. |
| **Paper trading first** | Alpaca provides a sandbox with fake money that behaves like the real market. We can test the full system without risking capital. |
| **IBKR as future fallback** | Interactive Brokers has wider market access. The `BrokerAdapter` interface makes swapping brokers possible. |
| **Trade-off** | Alpaca only supports US equities. If we need futures/options/crypto, we'd need IBKR. But for MVP, US stocks are sufficient. |

### Event Bus: Redis Streams

| Decision | Reasoning |
|----------|-----------|
| **Redis Streams** | Durable, ordered message delivery with consumer groups. Built into Redis (no separate Kafka cluster needed). |
| **Not Kafka** | Kafka is the gold standard for event streaming but requires a complex multi-node cluster. Redis Streams gives us 90% of the features with 10% of the operational complexity. |
| **Trade-off** | Redis Streams lacks Kafka's partitioning and exactly-once semantics. But for a single-user system processing hundreds (not millions) of events/second, Redis is more than sufficient. |
| **Consumer groups** | Enable at-least-once delivery — if a consumer crashes mid-processing, the message stays until acknowledged. |
| **MAXLEN trimming** | Streams are capped at 100,000 messages to bound memory. Old events are already persisted in PostgreSQL. |

### Database: PostgreSQL

| Decision | Reasoning |
|----------|-----------|
| **PostgreSQL** | Battle-tested relational database. JSONB support for flexible event payloads. Table partitioning for time-series data. |
| **Event table partitioning** | Monthly partitions (events_2026_01, events_2026_02, etc.) for efficient time-range queries and easy data lifecycle management (drop old partitions). |
| **asyncpg** | Async PostgreSQL driver for non-blocking database operations. Fastest Python PostgreSQL driver available. |
| **Trade-off** | We considered TimescaleDB (PostgreSQL extension for time-series) but decided vanilla PostgreSQL with partitioning was simpler and sufficient for our data volume. |

### API: FastAPI + Pydantic

| Decision | Reasoning |
|----------|-----------|
| **FastAPI** | Async-native, automatic OpenAPI docs, built-in request validation via Pydantic, WebSocket support. |
| **Pydantic** | Type-safe data validation everywhere — config files, API requests/responses, domain models. Catches errors at the boundary, not deep in business logic. |
| **Trade-off** | Django/Flask have larger ecosystems, but FastAPI's async-first design and automatic docs are better suited for a real-time API serving a mobile app. |

### Mobile: React Native (Expo)

| Decision | Reasoning |
|----------|-----------|
| **React Native** | Single codebase for iOS and Android. Large community. Expo simplifies build/deploy. |
| **Expo** | Managed workflow avoids native build complexity. Provides push notifications (expo-notifications), secure storage (expo-secure-store), and biometrics (expo-local-authentication) out of the box. |
| **Trade-off** | Native apps would be faster and more polished. But for a personal-use app with simple screens (dashboard, positions, kill switch), React Native is more than sufficient and halves the development effort. |

### Monitoring: Prometheus + Grafana + Loki

| Decision | Reasoning |
|----------|-----------|
| **Prometheus** | Pull-based metrics collection. Industry standard for container monitoring. Histogram support for latency tracking. |
| **Grafana** | Powerful dashboarding with alerting. Visualizes trading metrics (P&L, positions, latency) and system metrics (CPU, memory, errors). |
| **Loki** | Log aggregation that integrates with Grafana. Query logs alongside metrics in the same dashboard. |
| **Promtail** | Ships container logs to Loki automatically. |
| **Trade-off** | Could have used CloudWatch (simpler, AWS-native). But Prometheus/Grafana gives better dashboards and works locally during development. |

### Containerization: Docker + Docker Compose

| Decision | Reasoning |
|----------|-----------|
| **Docker** | Reproducible builds. Same environment locally and in production. Multi-stage builds keep images small. |
| **Docker Compose** | Orchestrates 9 services locally with one command (`docker compose up`). |
| **Trade-off** | Kubernetes would provide better orchestration in production. But for a single-machine deployment, Docker Compose is dramatically simpler. |

### Configuration: YAML + Pydantic Validation

| Decision | Reasoning |
|----------|-----------|
| **YAML** | Human-readable configuration. Supports nested structures for complex settings. |
| **Layered loading** | `base.yaml` → `{env}.yaml` override pattern. Same base config, different limits for dev/paper/live. |
| **Pydantic validation** | Every config field is typed and validated at load time. A typo in the config file fails fast with a clear error, not silently at 2 PM during trading. |
| **Trade-off** | Environment variables are simpler but don't handle nested config well. YAML with Pydantic gives us structure + validation. |

---

## 5. Project Structure and Organization {#5-project-structure}

```
algo-trading/
├── src/algo_trading/               # Main Python package
│   ├── api/                        # FastAPI backend (routes, auth, security)
│   ├── config/                     # Config loading, validation, market calendar
│   ├── event_bus/                  # Redis Streams + in-process event bus
│   ├── event_store/                # PostgreSQL event persistence
│   ├── execution/                  # Broker adapters (Alpaca)
│   ├── market_data/                # WebSocket data handler + normalizer
│   ├── metrics/                    # Prometheus instrumentation
│   ├── notification/               # Push/email/SMS notification service
│   ├── order/                      # Order manager, models, reconciliation
│   ├── reports/                    # EOD report generation
│   ├── risk/                       # Risk manager + kill switch
│   ├── shared/                     # Domain models (Bar, Quote, Trade, Event)
│   ├── strategy/                   # Strategy engine + plugin implementations
│   └── system/                     # TradingEngine wiring + scheduler
├── tests/                          # Test suite
│   ├── unit/                       # Fast, no external dependencies
│   ├── integration/                # Requires Redis + PostgreSQL
│   └── e2e/                        # Requires Alpaca paper trading
├── mobile/                         # React Native (Expo) app
│   └── src/
│       ├── screens/                # UI screens (Dashboard, Positions, KillSwitch, etc.)
│       └── services/               # API client, auth, secure storage, biometrics
├── config/                         # YAML configuration files
│   ├── base.yaml                   # Shared defaults
│   ├── dev.yaml                    # Local development overrides
│   ├── paper.yaml                  # Alpaca paper trading overrides
│   └── live.yaml                   # Production overrides (strictest limits)
├── docker/                         # Docker configs for infrastructure services
│   ├── postgres/init.sql           # Database schema + partitioning
│   ├── redis/redis.conf            # Redis configuration
│   ├── prometheus/prometheus.yml   # Metrics scraping config
│   ├── grafana/                    # Dashboard definitions + provisioning
│   ├── loki/                       # Log aggregation config
│   ├── promtail/                   # Log shipping config
│   └── caddy/Caddyfile             # TLS reverse proxy config
├── docker-compose.yml              # All 9 services orchestrated
├── Dockerfile                      # Multi-stage Python build
├── pyproject.toml                  # Dependencies, linting, testing config
├── Makefile                        # Development commands
└── algo-trading-system-blueprint.md # Canonical design reference
```

### Why This Structure?

- **Feature-based packages** (not layer-based). Each package (`risk/`, `order/`, `strategy/`) contains everything for that feature — models, logic, tests. This makes it easy to understand one feature without reading the entire codebase.
- **`shared/`** contains only truly shared domain models (Bar, Quote, Trade, Event) that multiple packages depend on.
- **`system/`** is the glue — it wires everything together but contains no business logic itself.

---

## 6. Phase 0: Foundation — Setting Up the Base {#6-phase-0-foundation}

Phase 0 establishes the project infrastructure and the ability to receive live market data. Nothing trades yet — it just listens.

### 6.1 Project Setup

**What was done:** Git repository, Python project structure, dependency management, linting, formatting, pre-commit hooks.

**Key decisions:**
- **`pyproject.toml`** — Modern Python packaging (replaces setup.py). Single file for project metadata, dependencies, tool config (ruff, black, mypy, pytest).
- **Ruff** — Extremely fast Python linter (written in Rust). Replaces flake8, isort, and several plugins. Rules enabled: pycodestyle, pyflakes, isort, bugbear, comprehensions, pyupgrade, type annotations, security (bandit), naming.
- **Black** — Opinionated code formatter. No debates about style — Black decides.
- **Mypy (strict mode)** — Static type checking. `strict = true` means every function must have type annotations. Catches type errors before runtime.
- **Pre-commit hooks** — Run lint, format, and type-check before every commit. Prevents bad code from entering the repository.

**Trade-off:** Strict typing and linting slow down initial development but prevent entire categories of bugs. In a financial system, this trade-off is heavily worth it.

### 6.2 Docker and Local Infrastructure

**What was done:** Dockerfile, docker-compose.yml with PostgreSQL, Redis, and the trading engine.

**Dockerfile (multi-stage build):**
```
Stage 1 (builder): Install build dependencies (gcc, libpq-dev), compile Python wheels
Stage 2 (runtime): Copy only compiled wheels + runtime libs, create non-root user
```
- **Why multi-stage?** Final image is small (~200MB vs ~800MB). No build tools in production = smaller attack surface.
- **Non-root user** — The app runs as user `algo`, not `root`. If the container is compromised, the attacker has limited permissions.

**Docker Compose services (9 total):**

| Service | Image | Purpose | Port |
|---------|-------|---------|------|
| trading-engine | Custom (Dockerfile) | Main Python trading app | 8000 |
| postgres | postgres:16-alpine | Event store database | 5432 |
| redis | redis:7-alpine | Event bus (Streams) | 6379 |
| prometheus | prom/prometheus:v2.53.0 | Metrics collection | 9090 |
| grafana | grafana/grafana:11.1.0 | Dashboards | 3000 |
| loki | grafana/loki:3.1.0 | Log aggregation | 3100 |
| promtail | grafana/promtail:3.1.0 | Log shipping | — |
| api-proxy | caddy:2-alpine | TLS reverse proxy | 443, 80 |
| api | Custom (Dockerfile) | API server (profile) | — |

**Key patterns:**
- **Health checks** on every service. Docker won't start dependent services until dependencies are healthy.
- **`depends_on` with `condition: service_healthy`** — PostgreSQL and Redis must be healthy before the trading engine starts.
- **Named volumes** — Data persists across container restarts (postgres-data, redis-data, etc.).
- **YAML anchors** (`&service-defaults`) — DRY config for shared service settings.

### 6.3 Configuration Management

**Loading order (later wins):**
1. `config/base.yaml` — shared defaults
2. `config/{env}.yaml` — environment-specific overrides (dev, paper, live)

**Example: Risk limits differ by environment:**
```yaml
# base.yaml (shared)
risk:
  max_daily_loss: "1000"
  max_trades_per_day: 20

# live.yaml (production — stricter)
risk:
  max_daily_loss: "500"
  max_trades_per_day: 10
```

**Pydantic validation:** Every config field is typed. If you set `max_daily_loss: "not_a_number"`, the system fails immediately at startup with a clear error, not at 2 PM when a trade triggers the check.

**Hot-reload support:** Some sections (symbols, risk limits, strategy parameters) can be reloaded without restarting. Others (broker, database, Redis connection) require a restart — the system warns you which sections need it.

**Market calendar:** Built-in NYSE holiday calendar and half-day (early close) schedule. The system knows not to trade on Christmas or to close early on Black Friday.

### 6.4 Structured Logging

**What:** All logs are JSON objects, not plain text strings.

**Why?** Plain text logs (`INFO: Order filled for AAPL`) are human-readable but machine-unfriendly. Structured JSON logs are both:
```json
{
  "timestamp": "2026-03-12T10:30:00Z",
  "level": "info",
  "component": "order_manager",
  "event": "order_filled",
  "symbol": "AAPL",
  "order_id": "abc-123",
  "filled_qty": 100,
  "avg_price": "150.25",
  "correlation_id": "req-456"
}
```

**Benefits:**
- Queryable with tools like `jq`, Loki, or CloudWatch
- **Correlation IDs** trace a single trading decision across all components (from signal → risk check → order → fill)
- Log categories (DATA, STRATEGY, ORDER, RISK, SYSTEM) for filtering
- Shipped to Loki via Promtail for centralized querying in Grafana

**Library:** `structlog` — adds structured context to Python's logging module.

### 6.5 Domain Models

**The foundation of the entire system.** Every component communicates through these models.

**`Bar` (OHLCV candlestick):**
```python
class Bar(BaseModel):
    symbol: str                    # e.g., "AAPL"
    timestamp: datetime            # UTC, timezone-aware
    open: Decimal                  # Opening price
    high: Decimal                  # Highest price in period
    low: Decimal                   # Lowest price in period
    close: Decimal                 # Closing price
    volume: int                    # Number of shares traded
    timeframe: str                 # "1m", "5m", "1h", "1d"
```

**Critical rule: `Decimal` for all prices and monetary values.**

Why not `float`? Because floating-point arithmetic has rounding errors:
```python
>>> 0.1 + 0.2
0.30000000000000004  # WRONG for financial calculations!

>>> Decimal("0.1") + Decimal("0.2")
Decimal("0.3")  # CORRECT
```

In a trading system, these tiny errors compound across thousands of transactions and produce incorrect P&L, incorrect risk checks, and incorrect tax reports. `Decimal` eliminates this entire category of bugs.

**Validation rules on Bar:**
- `high >= low` (always true for valid market data)
- All OHLC values within `[low, high]` bounds
- Timestamp must be UTC
- No future timestamps
- No negative prices

**`Event` (base event model):**
```python
class Event(BaseModel):
    id: UUID                       # Unique event ID
    event_type: EventType          # Enum (BAR_ARRIVED, SIGNAL_GENERATED, ORDER_FILLED, etc.)
    timestamp: datetime            # When it happened (UTC)
    source: str                    # Which component created it
    correlation_id: UUID           # Links related events together
    payload: dict                  # Flexible data (JSONB in PostgreSQL)
    symbol: str | None             # Optional: which stock
    strategy_id: str | None        # Optional: which strategy
```

### 6.6 Event Bus

**The nervous system of the application.** Every component publishes events, and interested components subscribe.

**Three implementations:**

1. **`InProcessEventBus`** — Direct function calls. Fastest possible. Used for the hot path.
2. **`RedisStreamsEventBus`** — Durable delivery via Redis. Used for async consumers (event store, notifications).
3. **`HotPathEventBus`** — Composite. Publishes to both simultaneously.

**Redis Streams specifics:**
- `XADD` to publish (with `MAXLEN ~100000` to cap stream size)
- `XREADGROUP` with consumer groups for at-least-once delivery
- `XACK` after successful processing
- If Redis goes down, events fall back to a local JSONL file (`event_bus_fallback.jsonl`)

**Trade-off:** Why not just use Redis for everything? Because the hot path (strategy evaluation → risk check → order) must be as fast as possible. Adding a network hop to Redis for every price tick would add milliseconds of latency. The in-process bus handles the hot path; Redis handles the async path.

### 6.7 Market Data Handler

**The system's eyes and ears.** Connects to Alpaca's market data stream via WebSocket and receives real-time price data.

**How it works:**
1. Opens a WebSocket connection to Alpaca's data stream
2. Subscribes to bars (candlesticks), quotes (bid/ask), and trades for configured symbols
3. Normalizes raw Alpaca messages into internal models (Bar, Quote, Trade)
4. Validates data (no negative prices, no future timestamps, OHLC consistency)
5. Publishes normalized events to the event bus

**Data normalization:**
- Alpaca sends data in their format → we convert to our internal format
- Symbol is uppercased and stripped
- Prices are converted to `Decimal`
- Timestamps are validated as UTC

**Resilience features:**

| Feature | What It Does | Why It Matters |
|---------|-------------|----------------|
| **Exponential backoff reconnection** | On disconnect, retry after 1s, 2s, 4s, 8s... up to 60s | Prevents hammering the server during outages |
| **Gap detection** | After reconnect, queries REST API for missed bars | Ensures no data gaps in strategy evaluation |
| **Stale data detection** | Background task checks every 1s. If no data for a symbol in 30s, emits `DataStale` event | Alerts if a symbol stops sending data (could indicate a halt or connection issue) |
| **Trading halt detection** | Detects when a stock is halted (SEC circuit breaker, news pending) | Prevents sending orders for halted stocks |
| **Clock sync** | Verifies local clock vs broker server time (max 5s drift) | Timestamp mismatches cause data to be rejected or orders to be misstimed |
| **Heartbeat tracking** | Tracks last data received per symbol | Enables stale detection and monitoring |

---

## 7. Phase 1: Strategy Engine — Making Trading Decisions {#7-phase-1-strategy-engine}

Phase 1 adds the brain of the system. It evaluates trading strategies and generates signals, but does not actually place orders yet.

### 7.1 The Strategy Plugin Contract

**The most important abstraction in the system.** Every strategy must implement this interface:

```python
class Strategy(ABC):
    def on_start(self, context: StrategyContext) -> list[Signal]:
        """Called once at startup. Receives warmup data and current positions."""

    def on_bar(self, symbol: str, bar: Bar) -> list[Signal]:
        """Called on every new candlestick. Primary decision point."""

    def on_tick(self, symbol: str, quote: Quote) -> list[Signal]:
        """Called on every quote update. Optional for tick-based strategies."""

    def on_fill(self, symbol: str, fill_price: Decimal, fill_qty: Decimal, signal_id: str) -> list[Signal]:
        """Called when an order fills. Update internal tracking."""

    def on_stop(self) -> list[Signal]:
        """Called at shutdown. Return EXIT signals to close positions if needed."""
```

**Design rules for strategies:**
1. **Pure functions** — Strategies must NOT access the broker, database, or network. Data in, signals out. Period.
2. **Deterministic** — Same bar sequence must produce the same signals. No randomness (unless seeded).
3. **Fast** — Must complete in <1ms. Pre-compute heavy work in `on_start()`.
4. **Signals are suggestions** — The risk manager may reject them. The strategy must not assume execution.

**Why these rules?**
- **Testability** — You can test a strategy with synthetic data without any external dependencies.
- **Replay** — You can replay historical data through a strategy and get the same signals.
- **Safety** — A buggy strategy can't accidentally talk to the broker or corrupt the database.
- **Composability** — You can run multiple strategies simultaneously without them interfering.

### 7.2 The Strategy Engine (Plugin Host)

The engine is the manager that orchestrates strategies:

1. **Discovery** — Reads config, finds strategy classes, instantiates them
2. **Routing** — Maintains a symbol → strategy mapping. When AAPL bar arrives, routes to all strategies watching AAPL.
3. **Warmup** — Before trading starts, provides 50 historical bars so indicators (like moving averages) can initialize.
4. **Lifecycle** — Calls `on_start()` at boot, `on_stop()` at shutdown.
5. **Failure isolation** — If strategy A crashes, strategy B keeps running.
6. **State serialization** — Saves/restores strategy state on restart.

### 7.3 Example Strategy: SMA Crossover

**What is SMA Crossover?** A classic trading strategy based on two Simple Moving Averages:
- **Fast SMA** (10-period) — responds quickly to price changes
- **Slow SMA** (30-period) — responds slowly, shows the trend

**Trading rules:**
- **Golden Cross** (fast SMA crosses above slow SMA) → BUY (uptrend starting)
- **Death Cross** (fast SMA crosses below slow SMA) → SELL (downtrend starting)

**Implementation details:**
```
Parameters (configurable via YAML):
  fast_period: 10   (number of bars for fast average)
  slow_period: 30   (number of bars for slow average)
  quantity: 10       (shares to trade)
  stop_loss_pct: 0.02  (2% stop loss)
  take_profit_pct: 0.05 (5% take profit)

Algorithm:
  1. Maintain a deque of close prices per symbol (sized to slow_period)
  2. On each bar:
     a. Append new close price
     b. If not enough data yet (< slow_period bars), return no signals
     c. Compute fast_sma = average of last 10 prices
     d. Compute slow_sma = average of last 30 prices
     e. Check for crossover:
        - If fast > slow AND wasn't before → Golden Cross → ENTRY_LONG signal
        - If fast < slow AND was above before → Death Cross → EXIT signal
  3. Track per-symbol state (_in_position) to avoid duplicate signals
```

**Signal includes bracket orders:**
- Entry: buy at market price
- Stop loss: sell if price drops 2% below entry (limits loss)
- Take profit: sell if price rises 5% above entry (locks in gain)

### 7.4 The Signal Model

```python
class Signal(BaseModel):
    signal_type: SignalType     # ENTRY_LONG, ENTRY_SHORT, EXIT, SCALE_IN, SCALE_OUT
    symbol: str                # Which stock
    quantity: Decimal           # How many shares
    price: Decimal | None      # Desired price (None = market price)
    urgency: SignalUrgency     # HIGH (market order), NORMAL, LOW (limit order)
    stop_loss: Decimal | None  # Protective stop price
    take_profit: Decimal | None # Profit target price
    strategy_id: str           # Which strategy generated this
    reason: str                # Human-readable explanation
    metadata: dict             # Extra data for debugging
```

### 7.5 Event Store (PostgreSQL)

**The system's long-term memory.** Every event is persisted to PostgreSQL.

**Schema:**
```sql
CREATE TABLE events (
    id          BIGSERIAL,
    event_type  VARCHAR(100),
    timestamp   TIMESTAMPTZ NOT NULL,
    source      VARCHAR(50),
    payload     JSONB,
    strategy_id VARCHAR(50),
    symbol      VARCHAR(20),
    correlation_id UUID,
    created_at  TIMESTAMPTZ DEFAULT now()
) PARTITION BY RANGE (timestamp);
```

**Key design decisions:**

| Decision | Reasoning |
|----------|-----------|
| **JSONB payload** | Events have different shapes (a bar event vs. an order event). JSONB lets us store any structure while still being queryable. |
| **Monthly partitions** | `events_2026_01`, `events_2026_02`, etc. Old months can be archived or dropped without touching current data. |
| **Three indexes** | `(event_type, timestamp)`, `(symbol, timestamp)`, `(strategy_id, timestamp)` — optimized for the three most common query patterns. |
| **GIN index on payload** | Enables querying inside the JSONB (e.g., find all events where `payload->>'order_id' = 'abc'`). |
| **JSONL fallback** | If PostgreSQL is unreachable, events write to `event_store_fallback.jsonl`. No data is lost. |

**Operations:**
- `write(event)` — Insert single event
- `write_batch(events)` — Batch insert for efficiency
- `replay(start, end, event_type, symbol, strategy_id, limit)` — Flexible querying for debugging and backtesting

---

## 8. Phase 2a: Order Management — Turning Decisions Into Orders {#8-phase-2a-order-management}

Phase 2a builds the order lifecycle, risk checks, and kill switch — tested in isolation before connecting to the broker.

### 8.1 Order Domain Models

**`Order` — The central model with a full lifecycle:**
```
States: PENDING_NEW → NEW → PARTIALLY_FILLED → FILLED
                    → CANCELLED
                    → REJECTED
                    → EXPIRED
```

Each order tracks:
- `id` — Internal unique identifier
- `client_order_id` — Unique ID sent to the broker (prevents duplicates)
- `broker_id` — ID assigned by the broker after acceptance
- `symbol`, `side` (BUY/SELL), `type` (MARKET/LIMIT/STOP/STOP_LIMIT)
- `quantity`, `limit_price`, `stop_price`
- `time_in_force` — DAY (expires at close), GTC (good till cancelled), IOC (immediate or cancel)
- `status` — Current lifecycle state
- `filled_qty`, `avg_fill_price` — Updated on fills
- `bracket_id`, `oco_group_id` — Links to related orders

**`Position` — What we currently own:**
```python
class Position(BaseModel):
    symbol: str
    quantity: Decimal        # Positive = long, negative = short
    avg_entry_price: Decimal # Weighted average of all fills
    current_price: Decimal   # Latest market price
    unrealized_pnl: Decimal  # (current_price - avg_entry) × quantity
    realized_pnl: Decimal    # Profit/loss from closed portions
```

### 8.2 The Order Manager

The Order Manager is a complex component with several sub-systems:

**Signal → Order Translation:**
The strategy says "buy AAPL" (a Signal). The Order Manager translates this into a concrete Order with all the details:

| Signal Urgency | Order Type | Time in Force | Rationale |
|----------------|-----------|---------------|-----------|
| HIGH | MARKET | IOC (immediate) | Urgent — get filled NOW |
| NORMAL | MARKET or LIMIT | DAY | Normal — fill today |
| LOW | LIMIT | GTC | Patient — wait for the price |

**Bracket Order Creation:**
When a signal has stop_loss and take_profit:
1. Create the **entry order** (buy AAPL at $150)
2. Create a **stop-loss order** (sell if price drops to $147 — limits loss to 2%)
3. Create a **take-profit order** (sell if price rises to $157.50 — locks in 5% gain)
4. Link all three with a shared `bracket_id`

**OCO (One-Cancels-Other):**
The stop-loss and take-profit orders are in an OCO group. When one fills, the other is automatically cancelled. This prevents:
- Taking a 5% profit AND hitting the 2% stop loss (which would mean selling twice the shares you own)

**Position Tracking:**
On every fill, the Position Tracker updates:

```
If ADDING to position (buying more of what you already own):
  new_avg = (old_qty × old_avg + fill_qty × fill_price) / (old_qty + fill_qty)

If REDUCING position (selling some of what you own):
  close_qty = min(fill_qty, abs(current_qty))
  realized_pnl += (fill_price - avg_entry) × close_qty

If REVERSING position (selling more than you own → going short):
  First realize P&L on the close portion, then open new position at fill price
```

**Position Sizing:**
Two methods are supported:

1. **Fixed Quantity** — Always trade 10 shares (simple, predictable)
2. **Fixed Fractional** — Risk a fixed percentage of equity per trade:
   ```
   shares = (equity × risk_pct) / (entry_price - stop_loss_price)
   ```
   Example: $100,000 equity, 1% risk, buy at $150, stop at $147:
   ```
   shares = ($100,000 × 0.01) / ($150 - $147) = $1,000 / $3 = 333 shares
   ```

**Trade-off:** Fixed fractional is smarter (scales with account size, adjusts for volatility). But fixed quantity is easier to reason about during testing. We support both.

### 8.3 The Risk Manager — 10 Checks That Cannot Be Bypassed

**The most critical safety component.** Every order passes through 10 checks in sequence. If any check fails, the order is rejected. No exceptions, no overrides.

**The pipeline runs synchronously** — the order waits for all checks to pass before being sent to the broker.

| # | Check | What It Prevents | Implementation |
|---|-------|-----------------|----------------|
| 1 | **Time Check** | Trading outside market hours (9:30 AM - 4:00 PM ET, weekdays only) | Timezone-aware datetime validation. Knows about holidays and half-days. |
| 2 | **Kill Switch Check** | Trading when the system is in emergency safe mode | Boolean check on kill switch state. Also checks if daily loss % exceeds auto-trigger threshold. |
| 3 | **Symbol Check** | Trading forbidden/halted stocks | Checks against forbidden list, halted symbols set, and optional watchlist (allow-list). |
| 4 | **Order Sanity Check** | Nonsensical orders (negative quantity, price wildly off from market) | Quantity > 0. Limit price within ±5% of current market price. Required fields present for order type. |
| 5 | **Position Limit Check** | Accumulating too much of one stock | Max shares per symbol (e.g., 100). Includes pending open orders in the count. |
| 6 | **Portfolio Exposure Check** | Risking too much of total capital | Max exposure as fraction of equity (e.g., 80%). Calculates delta exposure accounting for position reversals. |
| 7 | **Daily Loss Check** | Losing more than allowed in one day | Hard cap on daily realized + unrealized losses (e.g., -$5,000). If breached, auto-activates kill switch. |
| 8 | **Trade Count Check** | Excessive trading (indicates a bug or runaway strategy) | Max trades per day (e.g., 20). Also helps with PDT rule compliance. |
| 9 | **Buying Power Check** | Placing orders you can't afford | Checks broker-reported buying power. Distinguishes between opening (requires margin) and closing (no margin needed) trades. |
| 10 | **Max Order Value Check** | Single order that's too large | Dollar value of order (qty × price) must be under cap (e.g., $25,000). |
| 11 | **Duplicate Order Check** | Same order sent twice within seconds (indicates a bug) | Tracks recent orders by (symbol, side, qty, type). Rejects if identical order sent within 2 seconds. |

**Key design decisions:**
- **Short-circuit evaluation** — stops on first failure (no point checking buying power if the market is closed)
- **Every decision is logged** — approved or rejected, with all check values (quantities, thresholds, actuals)
- **PortfolioState is immutable** — a snapshot is taken before evaluation, ensuring consistency across all checks
- **All monetary calculations use Decimal** — risk checks must be exact, not approximate

### 8.4 The Kill Switch

**The nuclear option.** When activated:
1. Cancel all open orders (market, limit, stop — everything)
2. Close all positions with market orders (sell everything immediately)
3. Disable all new order submission (safe mode)
4. Send emergency alerts (push + SMS + email)

**Trigger conditions:**
- **Manual** — from the mobile app (requires MFA), direct API call
- **Automatic** — daily loss exceeds threshold (e.g., -5% of equity)
- **Reconciliation** — positions don't match between internal state and broker

**Recovery:** Manual reset required. You must explicitly re-enable trading. This prevents accidental resumption after a crisis.

---

## 9. Phase 2b: Execution and Wiring — Connecting to the Broker {#9-phase-2b-execution-and-wiring}

Phase 2b connects all the pieces and talks to the real (paper) broker.

### 9.1 Execution Gateway (Broker Adapter Pattern)

**The Adapter Pattern:** We define a `BrokerAdapter` interface that the rest of the system uses. The `AlpacaAdapter` implements this interface. If we switch to Interactive Brokers, we only change one class.

```python
class BrokerAdapter(ABC):
    async def connect(self) -> None: ...
    async def disconnect(self) -> None: ...
    async def get_account(self) -> AccountInfo: ...
    async def get_positions(self) -> list[Position]: ...
    async def submit_order(self, order: Order) -> BrokerOrderResult: ...
    async def cancel_order(self, broker_order_id: str) -> None: ...
    async def get_order_status(self, broker_order_id: str) -> OrderUpdate: ...
    async def subscribe_order_updates(self, handler: Callable) -> None: ...
```

**Alpaca implementation specifics:**

| Feature | Implementation | Why |
|---------|---------------|-----|
| **Rate limiter** | Token bucket, 200 requests/minute | Alpaca enforces this limit; exceeding it gets you temporarily blocked |
| **Circuit breaker** | After 3 consecutive API errors, stops sending orders | Prevents hammering a broken API and potentially corrupt state |
| **Order status polling** | Fallback for missed WebSocket updates | WebSocket may drop events; periodic polling catches any we missed |
| **Order update streaming** | WebSocket subscription for real-time fills | Primary fill notification mechanism; low latency |
| **Async wrapper** | `run_in_executor()` around sync SDK calls | The alpaca-py SDK is synchronous; we wrap it to avoid blocking the event loop |

**Status mapping:** Alpaca uses different status names than our internal model. The adapter translates:
```
Alpaca: ACCEPTED → Internal: NEW
Alpaca: PARTIAL_FILL → Internal: PARTIALLY_FILLED
Alpaca: DONE_FOR_DAY → Internal: EXPIRED
```

### 9.2 Position Reconciliation

**Why reconciliation?** The broker is the source of truth for what you actually own. Our internal position tracker might drift due to missed fill events, bugs, or network issues. Reconciliation catches this.

**When it runs:**
- **Startup** — before any trading begins
- **Hourly** — during market hours
- **End of day** — final check after market close

**Algorithm:**
1. Fetch positions from broker API
2. Compare quantity and avg_entry_price with internal PositionTracker
3. If discrepancy found:
   - Log the details (expected vs. actual)
   - Alert via notification service
   - Optionally trigger kill switch (if discrepancy is severe)

### 9.3 The Hot Path Wired Together

**The complete synchronous path for a single trade:**

```
1. Alpaca WebSocket sends a 1-minute bar for AAPL
2. Market Data Handler normalizes it → Bar model
3. Event published: BAR_ARRIVED
4. Strategy Engine receives bar, routes to SMA Crossover strategy
5. Strategy computes SMAs, detects golden cross
6. Strategy returns: Signal(ENTRY_LONG, AAPL, qty=10, stop_loss=$147, take_profit=$157.50)
7. Event published: SIGNAL_GENERATED
8. Order Manager translates signal → 3 Orders (entry + stop + take_profit)
9. Risk Manager evaluates entry order against PortfolioState:
   - Time check: ✓ (it's 10:30 AM ET, Tuesday)
   - Kill switch: ✓ (not active)
   - Symbol: ✓ (AAPL is on watchlist)
   - Sanity: ✓ (qty=10, price reasonable)
   - Position limit: ✓ (currently 0 AAPL, max 100)
   - Exposure: ✓ (adding $1,500 to $80,000 portfolio = 51.8%, under 80%)
   - Daily loss: ✓ (currently +$200 today)
   - Trade count: ✓ (3 trades today, max 20)
   - Buying power: ✓ ($50,000 available)
   - Max order value: ✓ ($1,500 < $25,000)
   - Duplicate: ✓ (no identical order in last 2 seconds)
10. Risk Manager: APPROVED
11. Order submitted to Alpaca via AlpacaAdapter
12. Event published: ORDER_SUBMITTED
13. Alpaca confirms: order accepted, broker_id = "abc123"
14. Event published: ORDER_ACCEPTED
15. Alpaca fills: 10 shares at $150.05
16. Event published: ORDER_FILLED
17. Position Tracker updates: AAPL position = 10 shares @ $150.05
18. Stop-loss and take-profit orders activated and submitted
19. Strategy receives on_fill() notification
```

All of this happens in milliseconds. Meanwhile, the async path persists every event to PostgreSQL, updates Prometheus metrics, and evaluates notification rules.

### 9.4 System Scheduler

**APScheduler** manages the trading day lifecycle:

| Schedule | Time | Action |
|----------|------|--------|
| Pre-market boot | 9:15 AM ET | Authenticate, reconcile, start data, launch strategies |
| Periodic reconciliation | Every hour (market hours) | Compare positions with broker |
| Post-market shutdown | 4:15 PM ET | Stop strategies, final reconciliation |
| EOD report | 4:30 PM ET | Generate and email daily report |

---

## 10. Phase 3: Notifications and Monitoring — Knowing What's Happening {#10-phase-3-notifications-and-monitoring}

### 10.1 Notification Service

**Three channels:**
- **FCM (Firebase Cloud Messaging)** — Push notifications to mobile app
- **SendGrid** — Email notifications and EOD reports
- **Twilio** — SMS for critical alerts

**Routing rules (what event triggers what channel):**

| Event | Channels | Priority | Batching |
|-------|----------|----------|----------|
| Order filled | Push | NORMAL | Yes (batched if >5/minute) |
| Daily loss approaching limit | Push + SMS | HIGH | No |
| Kill switch activated | Push + SMS + Email | CRITICAL | Never batched |
| EOD report | Email | LOW | N/A |
| System error | Push | HIGH | No |
| Risk check rejected | Push | NORMAL | Yes |

**Rate limiting:** Token bucket algorithm. Non-critical events (fills) batch over 5-second windows to avoid notification spam during active trading. Critical events (kill switch) always send immediately.

### 10.2 Prometheus Metrics

**What is instrumented:**

| Metric Type | Metric | What It Measures |
|-------------|--------|-----------------|
| Counter | `order_count{status=filled/rejected/cancelled}` | How many orders by outcome |
| Counter | `error_count{category=data/broker/system}` | Error frequency by category |
| Gauge | `positions_active` | Number of open positions right now |
| Gauge | `positions_total_exposure` | Total dollar value at risk |
| Gauge | `pnl_realized` | Money made/lost today (closed trades) |
| Gauge | `pnl_unrealized` | Paper gain/loss on open positions |
| Gauge | `pnl_daily_total` | Realized + unrealized |
| Histogram | `latency_data_to_signal` | How fast we make decisions |
| Histogram | `latency_signal_to_order` | How fast we execute decisions |
| Histogram | `latency_order_to_fill` | How fast the broker fills us |

**Why histograms for latency?** Histograms track the distribution, not just the average. We care about the 99th percentile (worst case), not just the average case.

### 10.3 Grafana Dashboards

**Two dashboards:**

1. **Trading Dashboard** — P&L chart over time, position count, total exposure, order flow (submitted vs. filled vs. rejected)
2. **System Health Dashboard** — Latency percentiles, error rates, connectivity status, uptime, memory/CPU usage

**Alerting:** Grafana alerts fire on:
- Latency spike (99th percentile > 500ms)
- Error rate above threshold
- Connection loss to broker or Redis

### 10.4 End-of-Day Report

**Generated daily at 4:30 PM ET. Sent via email.**

**Sections:**
1. **Executive Summary** — Total P&L, trade count, win rate (% of trades that made money), average win/loss size, largest win/loss
2. **Trade Detail Table** — Entry/exit time, symbol, side, quantity, prices, P&L, slippage (intended vs. actual price), broker fees
3. **Risk Metrics** — Max intraday drawdown, max portfolio exposure, any risk check near-misses, kill switch activations
4. **System Health** — Uptime, data gaps, order rejections, reconnection count, error count

**Format:** HTML email (for readability) + CSV attachment (for analysis in Excel/Google Sheets)

---

## 11. Phase 4: Mobile App — Control From Your Phone {#11-phase-4-mobile-app}

### 11.1 FastAPI Backend

**Why a separate API?** The trading engine runs its own hot loop. We don't want mobile app requests interfering with trading. The API server reads from the same state but serves it via HTTP/WebSocket.

**Endpoints:**

| Method | Endpoint | Purpose | Auth Required |
|--------|----------|---------|---------------|
| POST | `/login` | Authenticate, get JWT tokens | No (this IS auth) |
| POST | `/refresh` | Refresh expired access token | Refresh token |
| POST | `/mfa/verify` | Verify TOTP code | Access token |
| GET | `/account` | Account value, buying power, daily P&L | Access token |
| GET | `/positions` | Open positions with P&L | Access token |
| GET | `/orders` | Active orders | Access token |
| GET | `/trades` | Today's completed trades | Access token |
| POST | `/orders/{id}/cancel` | Cancel a specific order | Access token |
| POST | `/positions/{symbol}/close` | Close a specific position | Access token |
| POST | `/kill-switch` | Activate kill switch | Access token + **MFA** |
| POST | `/kill-switch/reset` | Re-enable trading | Access token + **MFA** |
| GET | `/system/status` | System health (GREEN/YELLOW/RED) | Access token |
| WS | `/ws` | Real-time position/P&L updates | Access token |

**Rate limiting:** Per-IP limiter (120 requests/minute, burst of 30). Exempt paths: `/health`, `/docs`, `/openapi.json`.

### 11.2 Security Architecture

**JWT Authentication:**
- **Access token** — short-lived (15 minutes). Used for every API call.
- **Refresh token** — long-lived (7 days). Used only to get a new access token.
- **Why short access tokens?** If stolen, they expire quickly. The refresh token is stored securely on the device (Keychain on iOS, Keystore on Android).
- **Algorithm:** HS256 (HMAC-SHA256). Secret stored in environment variable, not in code.

**MFA (Multi-Factor Authentication):**
- Required for kill switch operations (activate and reset)
- **TOTP (Time-based One-Time Password)** — same as Google Authenticator
- 30-second time steps, allows 1-step skew (to handle clock differences)
- **Anti-replay** — consumed codes are tracked per time step; a code can only be used once

**Why MFA for kill switch?** The kill switch closes all positions and cancels all orders. If someone steals your phone or JWT token, MFA prevents them from activating it maliciously. Conversely, if you accidentally tap it, the MFA prompt gives you a moment to reconsider.

### 11.3 React Native Mobile App

**Technology:** React Native with Expo (iOS + Android from one codebase)

**Screens:**

| Screen | Features |
|--------|----------|
| **Login** | Biometric auth (fingerprint/face) or password. Stores tokens in secure storage. |
| **Dashboard** | Account balance, buying power, daily P&L (green/red), system status indicator (green/yellow/red dot) |
| **Positions** | List of open positions. Each shows: symbol, quantity, entry price, current price, unrealized P&L. "Close" button per position. "Close All" button. |
| **Orders** | Active orders with status. Cancel button per order. |
| **Trade Log** | Today's completed trades. Searchable. |
| **Kill Switch** | Prominent red button. MFA confirmation dialog. Status indicator (active/inactive). Reset button (also requires MFA). |
| **Settings** | API server URL, Alpaca fallback keys, push notification settings. |

**Key technical details:**

| Feature | Implementation | Why |
|---------|---------------|-----|
| **Secure storage** | `expo-secure-store` (iOS Keychain / Android Keystore) | JWT tokens encrypted at rest on device |
| **Biometric auth** | `expo-local-authentication` | Faster login than typing passwords; leverages device security |
| **Push notifications** | `expo-notifications` (FCM) | Real-time alerts without polling |
| **HTTP client** | Custom fetch with `AbortController` timeout | Prevents hanging requests |
| **Auto token refresh** | On 401 response, automatically refreshes and retries | Seamless UX without manual re-login |

**Alpaca Direct Fallback:**
If the trading server is unreachable (crashed, network issue), the app can talk directly to Alpaca's API using a separate, **read-only** API key stored securely on the device. This provides:
- View positions and account status
- Emergency position closure (using a separate close-only key)
- This is the "break glass in case of emergency" feature

### 11.4 TLS Termination

**Caddy** serves as a reverse proxy in front of the API server:
- Automatic HTTPS certificate management (Let's Encrypt)
- TLS 1.3 for all mobile app → server communication
- HTTP → HTTPS redirect

---

## 12. Phase 5: Production Deployment — Going Live {#12-phase-5-production-deployment}

*Note: Phase 5 is not yet implemented. This describes the planned architecture.*

### 12.1 AWS Infrastructure

| Component | AWS Service | Specification | Why |
|-----------|------------|---------------|-----|
| Compute | EC2 c5.large | 2 vCPU, 4GB RAM | Compute-optimized for low-latency trading. us-east-1 region (closest to NYSE). |
| Database | RDS PostgreSQL | db.t3.medium, Multi-AZ | Automatic failover. Daily snapshots. Encrypted at rest. |
| Cache | ElastiCache Redis | cache.t3.micro | Managed Redis with in-transit encryption. |
| Load Balancer | ALB | Public subnet | TLS termination for mobile API. |
| Secrets | Secrets Manager | — | API keys never in code or env files. |
| Logs | S3 | Encrypted bucket | Long-term log archive with lifecycle policies. |

**Network:** VPC with public and private subnets. Trading engine in private subnet (not directly accessible from internet). ALB in public subnet handles mobile API traffic.

### 12.2 Watchdog

**Independent monitoring process** (AWS Lambda in us-west-2 — different region from the main system):
- Pings trading engine health endpoint every 1 minute during market hours
- After 3 consecutive failures:
  1. Sends SMS + push emergency alert
  2. Calls Alpaca API directly to cancel orders and close positions
  3. Optionally triggers EC2 auto-restart

**Why a separate region?** If us-east-1 has an outage, the watchdog in us-west-2 can still act.

### 12.3 Gradual Go-Live

1. Paper trade for 2+ weeks with zero bugs
2. Test every risk limit (trip each one and verify it works)
3. Test kill switch (manual and automatic)
4. Go live at **1/10th position sizes** for the first week
5. Monitor P&L, reconciliation, latency daily
6. Gradually increase to full sizes over 2-4 weeks

**Rule: Never deploy during market hours.** New versions go to paper trading first, then promoted to live during evenings/weekends.

---

## 13. Testing Strategy: How We Verify Correctness {#13-testing-strategy}

### Why Testing Matters More Here

In a web app, a bug shows the wrong data. In a trading system, a bug loses money. Our testing is rigorous because the cost of failure is high.

### Test Pyramid

```
         ╱╲
        ╱E2E╲         Few, slow, expensive (real broker)
       ╱──────╲
      ╱ Integr. ╲     Medium, test component interactions
     ╱────────────╲
    ╱  Unit Tests   ╲  Many, fast, test individual functions
   ╱──────────────────╲
```

### 13.1 Unit Tests

**Location:** `tests/unit/`
**Requirements:** None (no external dependencies)
**Speed:** Fast (<1 second each)

**What we unit test:**

| Component | What's Tested | Why |
|-----------|--------------|-----|
| **Risk Manager** | Each of the 10 checks individually (both approve and reject cases) | A missed rejection means an unsafe order goes through |
| **Order lifecycle** | State transitions (PENDING→NEW→FILLED, invalid transitions rejected) | Wrong state = wrong behavior (e.g., trying to fill a cancelled order) |
| **Position tracker** | P&L calculation after buys, sells, partial fills, reversals | Wrong P&L = wrong risk decisions = bad trades |
| **SMA Crossover** | Deterministic price sequences → expected signals | Strategy must be predictable and correct |
| **Config loading** | Valid config loads, invalid config fails with clear error | Bad config at runtime = unpredictable behavior |
| **Data normalization** | Valid market data passes, malformed data rejected | Bad data in = bad signals out |
| **JWT auth** | Token generation, validation, expiry, refresh flow | Auth bugs = unauthorized access to your trading account |
| **Notification routing** | Event type → correct channels based on rules | Missing critical alert could mean unnoticed losses |

**Testing patterns:**
- **Parametrized tests** — one test function, many inputs/outputs (especially for risk checks)
- **Mock builders** — Helper functions that create test Orders, Positions, PortfolioStates with sensible defaults
- **Decimal assertions** — Compare money values with exact Decimal equality, never approximate float comparison

### 13.2 Integration Tests

**Location:** `tests/integration/`
**Requirements:** Running Redis and PostgreSQL (via Docker)
**Speed:** Medium (seconds each)

**What we integration test:**

| Test | What's Verified |
|------|----------------|
| **Market data → Redis event bus** | WebSocket data arrives, normalizes, publishes to Redis stream, consumer reads it |
| **Signal → risk → order → fill pipeline** | Full hot path end-to-end within the system |
| **Event store write + replay** | Events persist to PostgreSQL and can be queried back |
| **Position reconciliation** | Deliberate discrepancy between internal state and broker is detected and alerted |
| **Kill switch flow** | API → kill switch → orders cancelled → positions closed → safe mode |
| **Notification dispatch** | Event triggers correct notification channel |

### 13.3 End-to-End Tests

**Location:** `tests/e2e/`
**Requirements:** Running Alpaca paper trading account
**Speed:** Slow (minutes)

**What we E2E test:**
- **Paper trading day simulation** — Boot system, connect to Alpaca, receive real market data, generate signals, place paper orders, verify fills, check P&L accuracy
- **Smoke test** — Boot → connect → receive data → events in DB (basic "does it work" check)

### 13.4 Test Configuration

```toml
# pyproject.toml
[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"          # Async tests run automatically
markers = [
    "unit",                     # No dependencies
    "integration",              # Needs Redis + PostgreSQL
    "e2e",                      # Needs Alpaca paper trading
    "slow",                     # Takes > 5 seconds
]
```

**Coverage:** Configured for HTML + terminal reports. Source is `algo_trading` package. Excludes test files and migrations.

**Running tests:**
```bash
make test              # All tests
make test-unit         # Unit tests only (fast, no Docker needed)
make test-integration  # Integration tests (needs Docker services)
make test-e2e          # E2E tests (needs Alpaca account)
```

---

## 14. Key Algorithms and Data Structures {#14-key-algorithms}

### 14.1 Position Averaging Algorithm

When you buy shares at different prices, the average entry price must be calculated correctly:

```
Scenario: Buy 50 AAPL @ $150, then buy 50 more @ $155

Step 1: position = {qty: 50, avg_entry: $150}
Step 2: Fill arrives: 50 shares @ $155
  → Same direction (both buys), so ADDING:
  → new_avg = (50 × $150 + 50 × $155) / (50 + 50)
  → new_avg = ($7,500 + $7,750) / 100 = $152.50
  → position = {qty: 100, avg_entry: $152.50}

Step 3: Sell 30 shares @ $160
  → Opposite direction (sell vs. existing long), so REDUCING:
  → close_qty = min(30, 100) = 30
  → realized_pnl = ($160 - $152.50) × 30 = $225
  → remaining = {qty: 70, avg_entry: $152.50} (avg unchanged)
```

### 14.2 Delta Exposure Calculation (Risk Manager)

When checking if a new order exceeds portfolio exposure limits, we need to handle the case where an order might be closing an existing position:

```
Scenario: You're short 50 AAPL and want to buy 80 AAPL

  Closing portion: min(80, 50) = 50 shares → REDUCES exposure by 50 × $150 = $7,500
  Opening portion: 80 - 50 = 30 shares → INCREASES exposure by 30 × $150 = $4,500
  Net delta exposure = -$7,500 + $4,500 = -$3,000 (exposure actually decreased!)

Without this calculation, the system would see "BUY 80 shares" and think
exposure is increasing by $12,000, which might incorrectly trigger a rejection.
```

### 14.3 SMA Crossover Detection

```
State tracking per symbol:
  prices: deque(maxlen=30)   # Stores last 30 close prices
  was_above: bool            # Was fast_sma > slow_sma on previous bar?

On each bar:
  1. Append close price to deque
  2. If len(prices) < 30: return [] (not enough data)
  3. fast_sma = mean(prices[-10:])   # Average of last 10
  4. slow_sma = mean(prices[-30:])   # Average of last 30
  5. is_above = fast_sma > slow_sma
  6. If NOT was_above AND is_above:  → GOLDEN CROSS → ENTRY_LONG
  7. If was_above AND NOT is_above:  → DEATH CROSS → EXIT
  8. was_above = is_above
```

### 14.4 Kill Switch Auto-Trigger

```
Every time daily P&L changes:
  total_pnl = daily_realized_pnl + daily_unrealized_pnl
  if total_pnl < 0:
    loss_pct = abs(total_pnl) / starting_equity
    if loss_pct > kill_switch_threshold (default 5%):
      activate_kill_switch(reason="Daily loss limit breached")
```

### 14.5 Token Bucket Rate Limiter

Used for both Alpaca API rate limiting and notification batching:

```
Bucket capacity: 200 tokens (requests)
Refill rate: 200 tokens per 60 seconds (3.33/sec)

Before sending request:
  1. Refill tokens based on elapsed time
  2. If tokens >= 1: consume token, send request
  3. If tokens < 1: wait until next refill, then send
```

---

## 15. Error Handling and Resilience Patterns {#15-error-handling}

### 15.1 Fallback Chains

Every critical component has a degraded mode:

| Component | Primary | Fallback | What's Lost |
|-----------|---------|----------|-------------|
| Event Bus | Redis Streams | JSONL file | Consumer groups, real-time delivery |
| Event Store | PostgreSQL | JSONL file | Querying, indexes, partitioning |
| Market Data | WebSocket | REST API polling | Real-time updates (now polling every few seconds) |
| Broker | Primary (Alpaca) | Mobile app direct-to-Alpaca | Automated trading (manual intervention only) |

### 15.2 Exponential Backoff

When a connection fails, we don't retry immediately (which would hammer the server). Instead:

```
Attempt 1: wait 1 second
Attempt 2: wait 2 seconds
Attempt 3: wait 4 seconds
Attempt 4: wait 8 seconds
...
Max wait: 60 seconds (capped)

On successful reconnection: reset to 1 second
```

### 15.3 Circuit Breaker (Broker)

```
State: CLOSED (normal) → OPEN (broken) → HALF_OPEN (testing)

CLOSED: Send orders normally. Track consecutive failures.
  If failures > 3: → OPEN

OPEN: Reject all orders immediately. Don't even try.
  After timeout (60s): → HALF_OPEN

HALF_OPEN: Allow ONE test order through.
  If succeeds: → CLOSED (reset failure count)
  If fails: → OPEN (restart timeout)
```

**Why?** Prevents the system from repeatedly sending orders to a broken broker API, which could:
- Trigger rate limits
- Create duplicate orders (if the broker received but our ack was lost)
- Waste time waiting for timeouts

### 15.4 Structured Error Handling

Errors are categorized for monitoring:

| Category | Examples | Response |
|----------|----------|----------|
| `data` | WebSocket drop, malformed bar, stale data | Reconnect, skip bad data, alert |
| `broker` | Order rejected, API timeout, rate limited | Circuit breaker, retry with backoff |
| `system` | Database down, Redis down, out of memory | Fallback to file, alert, degrade gracefully |
| `risk` | Order rejected by risk check | Log, notify strategy (signal not executed) |

---

## 16. Security Architecture {#16-security}

### 16.1 Layers of Security

| Layer | Protection | Implementation |
|-------|-----------|----------------|
| **Secrets** | API keys never in code | AWS Secrets Manager (prod), env vars (dev) |
| **Authentication** | Only authorized users access API | JWT tokens (HS256, short-lived) |
| **Authorization** | Critical actions need extra verification | MFA (TOTP) for kill switch |
| **Transport** | Data encrypted in transit | TLS 1.3 via Caddy proxy |
| **Storage** | Data encrypted at rest | RDS encryption, S3 encryption |
| **Device** | Tokens protected on mobile | expo-secure-store (Keychain/Keystore) |
| **Network** | Minimize attack surface | VPC, private subnets, security groups |
| **Container** | Limit blast radius | Non-root user, minimal base image |

### 16.2 API Key Strategy (Production)

| Key | Permissions | Used By |
|-----|------------|---------|
| Trading engine key | Full access (trade, read, close) | Main application |
| Mobile app fallback key | Read + close only | Mobile app direct-to-Alpaca |
| Watchdog key | Read + emergency close | Independent watchdog Lambda |

**Why separate keys?** Principle of least privilege. If the mobile app key is compromised, the attacker can see positions and close them, but cannot place new trades.

---

## 17. Trade-offs and Design Decisions Summary {#17-trade-offs}

### Architecture Trade-offs

| Decision | What We Chose | Alternative | Why We Chose This |
|----------|--------------|-------------|-------------------|
| Event bus | Redis Streams | Apache Kafka | Simpler operations, sufficient for single-user volume |
| Hot path | Synchronous in-process | Everything through Redis | Speed: no network hop for critical trading decisions |
| Database | PostgreSQL + partitioning | TimescaleDB | Simpler, sufficient for our data volume |
| Mobile | React Native (Expo) | Native iOS/Android | Half the development effort, good enough for personal use |
| Containerization | Docker Compose | Kubernetes | Much simpler for single-machine deployment |
| Monitoring | Prometheus + Grafana | AWS CloudWatch | Better dashboards, works locally during dev |
| Config | YAML + Pydantic | Environment variables | Structured nested config with validation |

### Code Quality Trade-offs

| Decision | What We Chose | Alternative | Why |
|----------|--------------|-------------|-----|
| `Decimal` everywhere | Exact arithmetic | Float (faster) | Financial correctness is non-negotiable |
| Strict mypy | Full type checking | Optional types | Catches bugs at development time, not at trading time |
| Pre-commit hooks | Enforce quality before commit | Manual review | Automated quality gate prevents regression |
| Plugin architecture | Strategies isolated | Strategies embedded | Testability, safety, composability |

### Safety Trade-offs

| Decision | What We Chose | Alternative | Why |
|----------|--------------|-------------|-----|
| 10 risk checks synchronous | Latency cost for safety | Async risk checks | Can't send an order and check risk after the fact |
| Kill switch requires manual reset | Inconvenience | Auto-resume after timeout | Prevents accidental trading resumption during a crisis |
| MFA for kill switch | Extra step | Single button | Prevents accidental activation |
| Broker is source of truth | Reconciliation overhead | Trust internal state | Internal state can drift; broker state is real |
| No hot deployments | Operational constraint | Rolling deploys | Deploy during market hours risks undefined behavior |

---

## 18. How to Explain This Project to Someone {#18-how-to-explain}

### The 30-Second Pitch

"I built a production-grade algorithmic trading system that automates stock trading. It connects to a broker, receives real-time market data, evaluates trading strategies, checks 10 risk limits before every order, and lets me monitor and intervene from my phone. It's built with Python, uses an event-driven architecture with Redis Streams, stores everything in PostgreSQL for audit, and runs in Docker containers."

### The 5-Minute Explanation

"The system has six layers:

1. **Data Layer** — Connects to Alpaca's WebSocket API, receives real-time stock prices, validates and normalizes the data.

2. **Strategy Layer** — A plugin system where trading strategies are pure functions. They receive price data and output buy/sell signals. I implemented an SMA crossover strategy as the first one.

3. **Risk Layer** — 10 synchronous safety checks that every order must pass: market hours, position limits, daily loss caps, buying power, duplicate detection. Plus a kill switch that can instantly close everything.

4. **Execution Layer** — Talks to the broker. Uses the adapter pattern so we can swap brokers. Rate limiting, circuit breaker, and reconciliation with the broker's view of our positions.

5. **Observation Layer** — Prometheus metrics, Grafana dashboards, structured JSON logging with Loki, push/email/SMS notifications, daily email reports.

6. **Control Layer** — FastAPI backend with JWT auth and MFA. React Native mobile app with biometric login, live dashboard, and a kill switch button.

The key architectural decision is the two-path design: the hot path (data → strategy → risk → order) is synchronous and fast. Everything else (logging, notifications, persistence) is asynchronous via Redis Streams. This gives us both speed and durability.

Every price and dollar amount uses Python's `Decimal` type instead of floats, because floating-point rounding errors are unacceptable in financial systems.

The system was built in phases: foundation → strategy → orders → execution → notifications → mobile app. Each phase was fully tested before moving on. The entire thing runs in Docker Compose with 9 services."

### Key Points to Emphasize

1. **Safety-first design** — The risk manager is non-negotiable. 10 checks, synchronous, short-circuit on failure.
2. **Event sourcing** — Every decision is logged and replayable. Complete audit trail.
3. **Graceful degradation** — If Redis goes down, events fall back to files. If PostgreSQL goes down, events fall back to files. The system keeps trading.
4. **Decimal arithmetic** — Zero floating-point errors in financial calculations.
5. **Plugin architecture** — Strategies are isolated, testable, and composable.
6. **Multi-layer testing** — Unit tests (fast, no dependencies), integration tests (with Redis/PostgreSQL), E2E tests (with real broker API).
7. **Mobile-first control** — Full monitoring and emergency intervention from your phone.

---

## Appendix A: Dependencies and Their Purpose

### Production Dependencies

| Package | Version | Purpose |
|---------|---------|---------|
| `alpaca-py` | ≥0.38.0 | Alpaca broker SDK (REST + WebSocket) |
| `redis` | ≥5.2.0 | Redis client (Streams for event bus) |
| `asyncpg` | ≥0.30.0 | Async PostgreSQL driver (fastest for Python) |
| `sqlalchemy[asyncio]` | ≥2.0.0 | ORM/query builder (used alongside asyncpg) |
| `fastapi` | ≥0.115.0 | Async web framework for mobile API |
| `uvicorn[standard]` | ≥0.32.0 | ASGI server to run FastAPI |
| `pyjwt` | ≥2.10.0 | JWT token creation and validation |
| `pyotp` | ≥2.9.0 | TOTP (Time-based One-Time Password) for MFA |
| `pydantic` | ≥2.10.0 | Data validation (models, config, API) |
| `pydantic-settings` | ≥2.7.0 | Environment variable settings management |
| `structlog` | ≥24.4.0 | Structured JSON logging |
| `apscheduler` | ≥3.10.0 | Task scheduler (pre-market, post-market, reconciliation) |
| `pyyaml` | ≥6.0.2 | YAML config file parsing |
| `httpx` | ≥0.28.0 | HTTP client for notification APIs (FCM, SendGrid, Twilio) |
| `prometheus-client` | ≥0.21.0 | Prometheus metrics instrumentation |
| `python-dateutil` | ≥2.9.0 | Date/time utilities |
| `pytz` | ≥2024.2 | Timezone support (US/Eastern for market hours) |

### Development Dependencies

| Package | Purpose |
|---------|---------|
| `pytest` | Test framework |
| `pytest-asyncio` | Async test support |
| `pytest-cov` | Coverage reporting |
| `pytest-mock` | Mocking utilities |
| `ruff` | Fast linter (replaces flake8 + isort) |
| `black` | Code formatter |
| `mypy` | Static type checker |
| `pre-commit` | Git hook manager |

---

## Appendix B: Configuration Reference

### Risk Configuration

```yaml
risk:
  max_position_size_per_symbol: 100    # Max shares per stock
  max_portfolio_exposure: "0.8"         # Max 80% of equity at risk
  max_loss_per_trade: "500"             # Max loss per single trade ($)
  max_daily_loss: "1000"                # Max daily loss before kill switch ($)
  max_trades_per_day: 20                # Max number of trades
  max_open_positions: 10                # Max simultaneous positions
  max_order_value: "25000"              # Max single order value ($)
  allowed_order_types:                  # Which order types are permitted
    - MARKET
    - LIMIT
    - STOP
    - STOP_LIMIT
  duplicate_order_window_seconds: 5     # Duplicate detection window
  kill_switch_daily_loss_pct: "0.05"    # Auto-kill at 5% daily loss
```

### Strategy Configuration

```yaml
strategy:
  default_timeframe: "1Min"
  max_concurrent_strategies: 5
  plugins:
    sma_crossover:
      class: "algo_trading.strategy.sma_crossover.SMACrossover"
      symbols: [AAPL, MSFT]
      timeframe: "5m"
      parameters:
        fast_period: 10
        slow_period: 30
        quantity: 10
        stop_loss_pct: "0.02"
        take_profit_pct: "0.05"
```

### Broker Configuration

```yaml
broker:
  primary: "alpaca"
  alpaca:
    api_key_env: "ALPACA_API_KEY"       # Env var name (not the key itself!)
    api_secret_env: "ALPACA_API_SECRET"
    base_url: "https://paper-api.alpaca.markets"
    data_feed: "iex"                     # IEX (free) vs SIP (paid, more data)
    max_orders_per_minute: 200           # Broker rate limit
```

---

## Appendix C: Database Schema

```sql
-- Main events table (partitioned by month)
CREATE TABLE events (
    id              BIGSERIAL,
    event_type      VARCHAR(100) NOT NULL,
    timestamp       TIMESTAMPTZ NOT NULL,
    source          VARCHAR(50),
    payload         JSONB,
    strategy_id     VARCHAR(50),
    symbol          VARCHAR(20),
    correlation_id  UUID,
    created_at      TIMESTAMPTZ DEFAULT now()
) PARTITION BY RANGE (timestamp);

-- Indexes for common query patterns
CREATE INDEX idx_events_type_time ON events (event_type, timestamp);
CREATE INDEX idx_events_symbol_time ON events (symbol, timestamp);
CREATE INDEX idx_events_strategy_time ON events (strategy_id, timestamp);
CREATE INDEX idx_events_correlation ON events (correlation_id);
CREATE INDEX idx_events_payload ON events USING GIN (payload);

-- Monthly partitions (example)
CREATE TABLE events_2026_01 PARTITION OF events
    FOR VALUES FROM ('2026-01-01') TO ('2026-02-01');
CREATE TABLE events_2026_02 PARTITION OF events
    FOR VALUES FROM ('2026-02-01') TO ('2026-03-01');
-- ... etc.

-- Default partition catches any out-of-range rows
CREATE TABLE events_default PARTITION OF events DEFAULT;

-- Function to create new partitions
CREATE FUNCTION create_events_partition(target_date DATE) RETURNS VOID AS $$
DECLARE
    partition_name TEXT;
    start_date DATE;
    end_date DATE;
BEGIN
    start_date := date_trunc('month', target_date);
    end_date := start_date + INTERVAL '1 month';
    partition_name := 'events_' || to_char(start_date, 'YYYY_MM');
    EXECUTE format(
        'CREATE TABLE IF NOT EXISTS %I PARTITION OF events FOR VALUES FROM (%L) TO (%L)',
        partition_name, start_date, end_date
    );
END;
$$ LANGUAGE plpgsql;
```

---

## Appendix D: Running the System

### Local Development

```bash
# 1. Clone and set up
git clone <repo-url>
cd algo-trading
make install-dev          # Create venv + install dependencies

# 2. Start infrastructure
docker compose up -d      # PostgreSQL, Redis, Prometheus, Grafana, Loki

# 3. Set environment variables
cp .env.example .env      # Edit with your Alpaca API keys

# 4. Run tests
make test-unit            # Fast, no external deps
make test-integration     # Needs Docker services running
make test-e2e             # Needs Alpaca paper account

# 5. Run the trading engine
make run                  # Starts in paper trading mode

# 6. Access dashboards
# Grafana: http://localhost:3000 (admin/admin)
# Prometheus: http://localhost:9090
# API docs: http://localhost:8000/docs
```

### Load Testing

```bash
make load-test-api        # Runs k6 load test against API endpoints
```

---

*This document covers the complete technical implementation of the algorithmic trading system as of Phase 4 completion. Phase 5 (production deployment) is planned but not yet implemented.*
