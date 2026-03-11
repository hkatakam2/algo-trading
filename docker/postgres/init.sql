-- Algo Trading System — Initial PostgreSQL Schema
-- Epic 0.2: Docker & Local Infrastructure
-- Epic 1.4: Event Store with partitioning strategy

-- Enable useful extensions
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- =============================================================================
-- Events table: core event store for event sourcing
-- =============================================================================
--
-- Partitioning strategy (by month):
--   The events table uses PostgreSQL declarative partitioning by RANGE on
--   the timestamp column. Each partition covers one calendar month.
--   Benefits:
--     - Efficient time-range queries (partition pruning)
--     - Easy data lifecycle: DROP old partitions instead of DELETE
--     - Parallel query across partitions
--   Management:
--     - Create partitions ahead of time (at least 3 months in advance)
--     - Monitor partition sizes; archive/drop partitions older than retention
--     - Default partition catches any rows that don't match a defined range
--
-- =============================================================================

CREATE TABLE events (
    id            BIGSERIAL,
    event_type    VARCHAR(100) NOT NULL,
    timestamp     TIMESTAMPTZ NOT NULL,
    source        VARCHAR(50)  NOT NULL,
    payload       JSONB        NOT NULL,
    strategy_id   VARCHAR(50),
    symbol        VARCHAR(20),
    correlation_id UUID,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (id, timestamp)
) PARTITION BY RANGE (timestamp);

-- Default partition: catches events outside defined ranges
CREATE TABLE events_default PARTITION OF events DEFAULT;

-- Create partitions for current and upcoming months
-- (adjust dates as needed for your deployment window)
DO $$
DECLARE
    start_date DATE;
    end_date DATE;
    partition_name TEXT;
BEGIN
    -- Create partitions for 6 months starting from 2026-01
    FOR i IN 0..5 LOOP
        start_date := DATE '2026-01-01' + (i || ' months')::INTERVAL;
        end_date := start_date + '1 month'::INTERVAL;
        partition_name := 'events_' || TO_CHAR(start_date, 'YYYY_MM');

        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS %I PARTITION OF events FOR VALUES FROM (%L) TO (%L)',
            partition_name, start_date, end_date
        );
    END LOOP;
END $$;

-- Query patterns: events by type+time, by symbol+time, by strategy+time
CREATE INDEX idx_events_type_time     ON events (event_type, timestamp);
CREATE INDEX idx_events_symbol_time   ON events (symbol, timestamp) WHERE symbol IS NOT NULL;
CREATE INDEX idx_events_strategy_time ON events (strategy_id, timestamp) WHERE strategy_id IS NOT NULL;
CREATE INDEX idx_events_correlation   ON events (correlation_id) WHERE correlation_id IS NOT NULL;

-- GIN index for JSONB payload queries
CREATE INDEX idx_events_payload ON events USING GIN (payload);

-- =============================================================================
-- Helper function: create a new monthly partition
-- Call this from a cron job or maintenance script to pre-create partitions.
-- =============================================================================
CREATE OR REPLACE FUNCTION create_events_partition(target_date DATE)
RETURNS TEXT
LANGUAGE plpgsql AS $$
DECLARE
    start_date DATE;
    end_date DATE;
    partition_name TEXT;
BEGIN
    start_date := DATE_TRUNC('month', target_date)::DATE;
    end_date := (start_date + '1 month'::INTERVAL)::DATE;
    partition_name := 'events_' || TO_CHAR(start_date, 'YYYY_MM');

    EXECUTE format(
        'CREATE TABLE IF NOT EXISTS %I PARTITION OF events FOR VALUES FROM (%L) TO (%L)',
        partition_name, start_date, end_date
    );

    RETURN partition_name;
END $$;

-- =============================================================================
-- Verify schema
-- =============================================================================
DO $$
BEGIN
    RAISE NOTICE 'Algo trading schema initialized successfully (with partitioning)';
END $$;
