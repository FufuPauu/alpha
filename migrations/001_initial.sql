CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS instrument (
    symbol text PRIMARY KEY,
    name text NOT NULL,
    search_key text NOT NULL,
    exchange text,
    country text,
    country_basis text,
    currency text,
    cik bigint,
    isin text,
    sector text,
    source_url text NOT NULL,
    observed_at timestamptz NOT NULL,
    last_researched_at timestamptz,
    active boolean NOT NULL DEFAULT true
);
CREATE INDEX IF NOT EXISTS instrument_search_idx ON instrument USING gin (search_key gin_trgm_ops);
CREATE INDEX IF NOT EXISTS instrument_schedule_idx ON instrument (country, last_researched_at, symbol) WHERE active;
CREATE INDEX IF NOT EXISTS instrument_isin_idx ON instrument (isin) WHERE isin IS NOT NULL;
CREATE INDEX IF NOT EXISTS instrument_cik_idx ON instrument (cik) WHERE cik IS NOT NULL;
ALTER TABLE instrument ADD COLUMN IF NOT EXISTS provider_pe double precision;
ALTER TABLE instrument ADD COLUMN IF NOT EXISTS provider_cap double precision;
ALTER TABLE instrument ADD COLUMN IF NOT EXISTS security_name text;

CREATE TABLE IF NOT EXISTS catalog_quote (
    symbol text PRIMARY KEY REFERENCES instrument(symbol) ON DELETE CASCADE,
    price numeric NOT NULL CHECK (price > 0),
    currency text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    observed_at timestamptz NOT NULL,
    retrieved_at timestamptz NOT NULL,
    source text NOT NULL
);
CREATE INDEX IF NOT EXISTS catalog_quote_observed_idx ON catalog_quote(observed_at);

CREATE TABLE IF NOT EXISTS source_response (
    cache_key text PRIMARY KEY,
    body bytea NOT NULL,
    retrieved_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS source_health (
    provider text PRIMARY KEY,
    next_request_at timestamptz,
    cooldown_until timestamptz,
    last_ok_at timestamptz,
    last_error_at timestamptz,
    last_error text
);
CREATE TABLE IF NOT EXISTS source_cursor (
    scope text PRIMARY KEY,
    next_cursor text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS job (
    id uuid PRIMARY KEY,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    key text NOT NULL UNIQUE,
    state text NOT NULL CHECK (state IN ('QUEUED', 'RUNNING', 'RETRY', 'DONE', 'FAILED')),
    priority integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    lease_token uuid,
    result jsonb,
    error text
);
CREATE INDEX IF NOT EXISTS job_due_idx ON job (priority DESC, due_at, created_at)
    WHERE state IN ('QUEUED', 'RETRY', 'RUNNING');
CREATE INDEX IF NOT EXISTS job_active_kind_idx ON job (kind, state, due_at)
    WHERE state IN ('QUEUED', 'RETRY', 'RUNNING');

CREATE TABLE IF NOT EXISTS analysis (
    id uuid PRIMARY KEY,
    symbol text NOT NULL,
    as_of timestamptz NOT NULL,
    snapshot jsonb NOT NULL,
    snapshot_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS analysis_symbol_idx ON analysis (symbol, created_at DESC);
CREATE INDEX IF NOT EXISTS analysis_created_recent_idx ON analysis(created_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS analysis_source_policy_symbol_idx
    ON analysis ((snapshot->>'data_source_policy'),symbol,as_of DESC,created_at DESC);
CREATE INDEX IF NOT EXISTS analysis_asof_recent_idx ON analysis(as_of DESC,id DESC);
CREATE INDEX IF NOT EXISTS analysis_latest_asof_idx ON analysis(symbol,as_of DESC,created_at DESC);
CREATE INDEX IF NOT EXISTS analysis_sector_latest_idx ON analysis((snapshot->'research_scope'->>'sector_key'),symbol,as_of DESC);
CREATE INDEX IF NOT EXISTS analysis_frozen_signal_idx ON analysis(as_of,symbol)
    WHERE snapshot ? 'selection_evidence';
CREATE INDEX IF NOT EXISTS analysis_eligible_signal_idx ON analysis(as_of,symbol)
    WHERE snapshot->'selection_evidence'->>'eligible'='true';
CREATE TABLE IF NOT EXISTS evaluation_capture (
    id text PRIMARY KEY,
    symbol text NOT NULL,
    at timestamptz NOT NULL,
    document jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS evaluation_capture_latest_idx ON evaluation_capture(symbol,at DESC);

CREATE TABLE IF NOT EXISTS paper_account (
    id integer PRIMARY KEY CHECK (id = 1),
    initial_cents bigint NOT NULL CHECK (initial_cents >= 0),
    cash_cents bigint NOT NULL CHECK (cash_cents >= 0),
    reserve_cents bigint NOT NULL CHECK (reserve_cents >= 0),
    write_authority boolean NOT NULL,
    enabled boolean NOT NULL,
    imported_from text
);
CREATE TABLE IF NOT EXISTS paper_event (
    id text PRIMARY KEY,
    at timestamptz NOT NULL,
    kind text NOT NULL,
    symbol text,
    amount_cents bigint,
    payload jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS paper_event_timeline_idx ON paper_event (at DESC, id);
CREATE INDEX IF NOT EXISTS paper_event_symbol_timeline_idx ON paper_event (symbol,at DESC,id DESC);
CREATE TABLE IF NOT EXISTS paper_lot (
    id text PRIMARY KEY,
    symbol text NOT NULL,
    issuer_key text NOT NULL,
    units integer NOT NULL CHECK (units > 0),
    cost_cents bigint NOT NULL CHECK (cost_cents >= 0),
    region text NOT NULL,
    style text NOT NULL,
    analysis_ref text NOT NULL,
    provisional boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS paper_lot_issuer_idx ON paper_lot (issuer_key);
CREATE TABLE IF NOT EXISTS paper_mark (
    symbol text PRIMARY KEY,
    observed_at timestamptz NOT NULL,
    document jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_decision (
    key text PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    symbol text NOT NULL,
    analysis_id uuid NOT NULL REFERENCES analysis(id),
    status text NOT NULL CHECK (status IN ('BUY', 'SKIPPED', 'BLOCKED')),
    reasons jsonb NOT NULL,
    evidence jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS paper_decision_at_idx ON paper_decision (at DESC, key);
ALTER TABLE paper_account ADD COLUMN IF NOT EXISTS managed boolean NOT NULL DEFAULT false;
CREATE TABLE IF NOT EXISTS paper_nav (
    at timestamptz PRIMARY KEY,
    document jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS manager_run (
    id uuid PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT now(),
    summary jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS manager_run_time_idx ON manager_run(at DESC);
CREATE TABLE IF NOT EXISTS manager_decision (
    run_id uuid NOT NULL REFERENCES manager_run(id),
    symbol text NOT NULL,
    analysis_id uuid REFERENCES analysis(id),
    action text NOT NULL CONSTRAINT manager_decision_action_v2_check
        CHECK(action IN ('BUY','OVERWEIGHT','HOLD','TRIM','EXIT','WAIT','FREE_CALL')),
    status text NOT NULL CHECK(status IN ('OBSERVED','EXECUTED','DEFERRED')),
    document jsonb NOT NULL,
    PRIMARY KEY(run_id,symbol)
);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='manager_decision'::regclass
                   AND conname='manager_decision_action_v2_check') THEN
        ALTER TABLE manager_decision DROP CONSTRAINT IF EXISTS manager_decision_action_check;
        ALTER TABLE manager_decision ADD CONSTRAINT manager_decision_action_v2_check
            CHECK(action IN ('BUY','OVERWEIGHT','HOLD','TRIM','EXIT','WAIT','FREE_CALL'));
    END IF;
END $$;
CREATE INDEX IF NOT EXISTS manager_decision_symbol_idx ON manager_decision(symbol,run_id);
CREATE TABLE IF NOT EXISTS app_config (
    key text PRIMARY KEY,
    value jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS legacy_analysis (
    id text PRIMARY KEY,
    kind text NOT NULL,
    symbol text,
    captured_at timestamptz,
    relative_path text NOT NULL,
    checksum text NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_journal (
    event_id text PRIMARY KEY REFERENCES paper_event(id),
    at timestamptz NOT NULL,
    symbol text NOT NULL,
    side text NOT NULL CHECK(side IN ('BUY','SELL')),
    document jsonb NOT NULL,
    document_sha256 text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS trade_journal_time_idx ON trade_journal(at DESC,event_id);
CREATE TABLE IF NOT EXISTS trade_notification (
    id text PRIMARY KEY,
    event_id text NOT NULL REFERENCES trade_journal(event_id),
    channel text NOT NULL CHECK(channel IN ('IN_APP','EMAIL')),
    state text NOT NULL CHECK(state IN ('READY','WAITING_CONFIG','SENDING','SENT','FAILED','UNKNOWN')),
    created_at timestamptz NOT NULL DEFAULT now(),
    due_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz,
    read_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    lease_token uuid,
    lease_until timestamptz,
    error_code text,
    destination text,
    receipt jsonb,
    UNIQUE(event_id,channel)
);
CREATE INDEX IF NOT EXISTS trade_notification_due_idx ON trade_notification(channel,state,due_at);
CREATE TABLE IF NOT EXISTS trade_outcome (
    event_id text NOT NULL REFERENCES trade_journal(event_id),
    horizon integer NOT NULL,
    version text NOT NULL,
    document jsonb NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(event_id,horizon,version)
);

-- Private notes are kept outside audited MCP snapshots and portfolio orders.
CREATE TABLE IF NOT EXISTS hub_document (
    digest text PRIMARY KEY,
    filename text NOT NULL,
    symbol text NOT NULL,
    isin text NOT NULL,
    published date NOT NULL,
    received timestamptz NOT NULL DEFAULT clock_timestamp(),
    body text NOT NULL,
    facts jsonb NOT NULL,
    topics jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS hub_document_identity ON hub_document(isin,received DESC);
