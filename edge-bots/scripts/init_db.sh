#!/usr/bin/env bash
# Database initialization script
# Creates tables and initial data for edge-bots

set -euo pipefail

DB_HOST="${POSTGRES_HOST:-localhost}"
DB_PORT="${POSTGRES_PORT:-5432}"
DB_NAME="${POSTGRES_DB:-edge_bots}"
DB_USER="${POSTGRES_USER:-edge_bots}"
DB_PASSWORD="${POSTGRES_PASSWORD}"

export PGPASSWORD="${DB_PASSWORD}"

log_info() { echo -e "\033[0;32m[INFO]\033[0m $1"; }
log_warn() { echo -e "\033[1;33m[WARN]\033[0m $1"; }
log_error() { echo -e "\033[0;31m[ERROR]\033[0m $1"; }

wait_for_db() {
    local retries=30
    local count=0
    while [ $count -lt $retries ]; do
        if pg_isready -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" > /dev/null 2>&1; then
            log_info "Database is ready"
            return 0
        fi
        count=$((count + 1))
        log_info "Waiting for database... ($count/$retries)"
        sleep 2
    done
    log_error "Database not ready after $retries attempts"
    exit 1
}

run_migrations() {
    log_info "Running database migrations..."
    
    # Create tables
    psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 << 'EOF'
    
    -- Positions table
    CREATE TABLE IF NOT EXISTS positions (
        id TEXT PRIMARY KEY,
        venue TEXT NOT NULL,
        symbol TEXT NOT NULL,
        channel TEXT,
        side TEXT CHECK (side IN ('long', 'short', 'flat')),
        qty REAL NOT NULL DEFAULT 0,
        avg_price REAL NOT NULL DEFAULT 0,
        realized_pnl REAL NOT NULL DEFAULT 0,
        unrealized_pnl REAL NOT NULL DEFAULT 0,
        entry_time TIMESTAMPTZ,
        entry_bar_idx INTEGER,
        notional REAL,
        fees_paid REAL DEFAULT 0,
        funding_paid REAL DEFAULT 0,
        orders_json JSONB DEFAULT '[]',
        updated_at TIMESTAMPTZ DEFAULT NOW()
    );
    
    CREATE INDEX IF NOT EXISTS idx_positions_venue_symbol ON positions(venue, symbol);
    CREATE INDEX IF NOT EXISTS idx_positions_channel ON positions(channel);
    
    -- Idempotency keys table
    CREATE TABLE IF NOT EXISTS idempotency_keys (
        key TEXT PRIMARY KEY,
        order_id TEXT NOT NULL,
        metadata_json JSONB,
        created_at TIMESTAMPTZ DEFAULT NOW()
    );
    
    -- PnL history
    CREATE TABLE IF NOT EXISTS pnl_history (
        id BIGSERIAL PRIMARY KEY,
        timestamp TIMESTAMPTZ NOT NULL,
        total_pnl REAL,
        realized_pnl REAL,
        unrealized_pnl REAL,
        by_channel_json JSONB
    );
    
    CREATE INDEX IF NOT EXISTS idx_pnl_history_timestamp ON pnl_history(timestamp);
    
    -- Execution state
    CREATE TABLE IF NOT EXISTS execution_state (
        key TEXT PRIMARY KEY,
        value_json JSONB,
        updated_at TIMESTAMPTZ DEFAULT NOW()
    );
    
    -- Trades
    CREATE TABLE IF NOT EXISTS trades (
        id BIGSERIAL PRIMARY KEY,
        symbol TEXT NOT NULL,
        venue TEXT NOT NULL,
        channel TEXT,
        side TEXT CHECK (side IN ('buy', 'sell')),
        qty REAL NOT NULL,
        price REAL NOT NULL,
        notional REAL,
        fees REAL,
        timestamp TIMESTAMPTZ NOT NULL,
        bar_idx INTEGER,
        is_entry BOOLEAN,
        position_id TEXT,
        created_at TIMESTAMPTZ DEFAULT NOW()
    );
    
    CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trades(timestamp);
    CREATE INDEX IF NOT EXISTS idx_trades_symbol_venue ON trades(symbol, venue);
    CREATE INDEX IF NOT EXISTS idx_trades_channel ON trades(channel);
    
    -- Health timeline
    CREATE TABLE IF NOT EXISTS health_timeline (
        id BIGSERIAL PRIMARY KEY,
        timestamp TIMESTAMPTZ NOT NULL,
        health_json JSONB,
        status_json JSONB
    );
    
    CREATE INDEX IF NOT EXISTS idx_health_timeline_timestamp ON health_timeline(timestamp);
    
    -- Alerts
    CREATE TABLE IF NOT EXISTS alerts (
        id BIGSERIAL PRIMARY KEY,
        timestamp TIMESTAMPTZ DEFAULT NOW(),
        level TEXT CHECK (level IN ('INFO', 'WARN', 'CRITICAL')),
        title TEXT NOT NULL,
        message TEXT,
        channels TEXT[],
        status TEXT CHECK (status IN ('pending', 'sent', 'failed')),
        response_json JSONB
    );
    
    CREATE INDEX IF NOT EXISTS idx_alerts_timestamp ON alerts(timestamp);
    
    -- ML Model versions
    CREATE TABLE IF NOT EXISTS ml_models (
        id BIGSERIAL PRIMARY KEY,
        version TEXT NOT NULL,
        model_type TEXT,
        metrics_json JSONB,
        artifact_path TEXT,
        created_at TIMESTAMPTZ DEFAULT NOW(),
        is_active BOOLEAN DEFAULT FALSE
    );
    
    CREATE INDEX IF NOT EXISTS idx_ml_models_version ON ml_models(version);
    CREATE INDEX IF NOT EXISTS idx_ml_models_active ON ml_models(is_active);
    
    -- ML Predictions
    CREATE TABLE IF NOT EXISTS ml_predictions (
        id BIGSERIAL PRIMARY KEY,
        timestamp TIMESTAMPTZ DEFAULT NOW(),
        signal_type TEXT,
        symbol TEXT,
        venue TEXT,
        prediction REAL,
        confidence REAL,
        model_version TEXT,
        features_json JSONB,
        actual_outcome BOOLEAN
    );
    
    CREATE INDEX IF NOT EXISTS idx_ml_predictions_timestamp ON ml_predictions(timestamp);
    CREATE INDEX IF NOT EXISTS idx_ml_predictions_symbol ON ml_predictions(symbol);
    CREATE INDEX IF NOT EXISTS idx_ml_predictions_version ON ml_predictions(model_version);
    
    -- Reconciliation records
    CREATE TABLE IF NOT EXISTS reconciliations (
        id BIGSERIAL PRIMARY KEY,
        timestamp TIMESTAMPTZ DEFAULT NOW(),
        venue TEXT,
        symbol TEXT,
        internal_qty REAL,
        exchange_qty REAL,
        drift_usd REAL,
        resolved BOOLEAN DEFAULT FALSE,
        resolved_at TIMESTAMPTZ,
        resolution_notes TEXT
    );
    
    CREATE INDEX IF NOT EXISTS idx_reconciliations_timestamp ON reconciliations(timestamp);
    CREATE INDEX IF NOT EXISTS idx_reconciliations_venue_symbol ON reconciliations(venue, symbol);
    
    -- Tax lots (for India tax compliance)
    CREATE TABLE IF NOT EXISTS tax_lots (
        id BIGSERIAL PRIMARY KEY,
        venue TEXT,
        symbol TEXT,
        side TEXT CHECK (side IN ('buy', 'sell')),
        qty REAL,
        price REAL,
        timestamp TIMESTAMPTZ,
        fy TEXT,  -- Financial year
        realized_pnl REAL,
        tax_paid REAL,
        tds_deducted REAL
    );
    
    CREATE INDEX IF NOT EXISTS idx_tax_lots_fy ON tax_lots(fy);
    CREATE INDEX IF NOT EXISTS idx_tax_lots_timestamp ON tax_lots(timestamp);
    
EOF
    
    log_info "Database migrations completed successfully"
}

main() {
    log_info "Starting database initialization..."
    wait_for_db
    run_migrations
    log_info "Database initialization completed successfully"
}

main "$@"