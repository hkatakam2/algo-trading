-- Algo Trading System — Initial PostgreSQL Schema
-- Epic 0.2: Docker & Local Infrastructure

-- Enable useful extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- =============================================================================
-- Events table: core event store for event sourcing
-- =============================================================================
CREATE TABLE events (
    id            BIGSERIAL PRIMARY KEY,
    event_type    VARCHAR(100) NOT NULL,
    timestamp     TIMESTAMPTZ NOT NULL,
    source        VARCHAR(50)  NOT NULL,
    payload       JSONB        NOT NULL,
    strategy_id   VARCHAR(50),
    symbol        VARCHAR(20),
    correlation_id UUID,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- Query patterns: events by type+time, by symbol+time, by strategy+time
CREATE INDEX idx_events_type_time     ON events (event_type, timestamp);
CREATE INDEX idx_events_symbol_time   ON events (symbol, timestamp) WHERE symbol IS NOT NULL;
CREATE INDEX idx_events_strategy_time ON events (strategy_id, timestamp) WHERE strategy_id IS NOT NULL;
CREATE INDEX idx_events_correlation   ON events (correlation_id) WHERE correlation_id IS NOT NULL;

-- GIN index for JSONB payload queries
CREATE INDEX idx_events_payload ON events USING GIN (payload);

-- =============================================================================
-- Verify schema
-- =============================================================================
DO $$
BEGIN
    RAISE NOTICE 'Algo trading schema initialized successfully';
END $$;
