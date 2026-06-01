-- AI Relationship Graph — PostgreSQL schema
-- All tables, indexes, and initial setup

-- ── companies ────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS companies (
    company_id              SERIAL PRIMARY KEY,
    company_name            TEXT NOT NULL,
    ticker                  TEXT UNIQUE NOT NULL,
    exchange                TEXT,
    country                 TEXT DEFAULT 'US',
    sector                  TEXT,
    subsector               TEXT,
    ai_layer                TEXT,
    cik                     TEXT,
    isin                    TEXT,
    figi                    TEXT,
    public_private_status   TEXT DEFAULT 'public',
    active_flag             BOOLEAN DEFAULT true,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_companies_ticker      ON companies (ticker);
CREATE INDEX IF NOT EXISTS idx_companies_company_id  ON companies (company_id);

-- ── evidence_sources ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS evidence_sources (
    evidence_id             SERIAL PRIMARY KEY,
    company_id              INTEGER REFERENCES companies(company_id),
    source_type             TEXT NOT NULL,
    source_title            TEXT,
    source_url              TEXT,
    source_date             DATE,
    filing_type             TEXT,
    document_period         TEXT,
    published_date          DATE,
    retrieved_date          DATE DEFAULT CURRENT_DATE,
    source_reliability_score INTEGER,
    raw_text_location       TEXT,
    summary                 TEXT,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_evidence_company_id   ON evidence_sources (company_id);

-- ── relationship_candidates ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS relationship_candidates (
    candidate_id            SERIAL PRIMARY KEY,
    source_company_id       INTEGER REFERENCES companies(company_id),
    target_company_name     TEXT,
    target_company_id       INTEGER REFERENCES companies(company_id),
    relationship_type       TEXT,
    ai_theme                TEXT,
    direct_or_indirect      TEXT DEFAULT 'direct',
    evidence_id             INTEGER REFERENCES evidence_sources(evidence_id),
    evidence_quote          TEXT,
    candidate_confidence_score INTEGER,
    candidate_status        TEXT DEFAULT 'candidate',
    review_notes            TEXT,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_candidates_source_company ON relationship_candidates (source_company_id);
CREATE INDEX IF NOT EXISTS idx_candidates_status         ON relationship_candidates (candidate_status);

-- ── approved_relationships ───────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS approved_relationships (
    relationship_id         SERIAL PRIMARY KEY,
    source_company_id       INTEGER REFERENCES companies(company_id),
    target_company_id       INTEGER REFERENCES companies(company_id),
    relationship_type       TEXT NOT NULL,
    ai_theme                TEXT,
    direct_or_indirect      TEXT DEFAULT 'direct',
    evidence_id             INTEGER REFERENCES evidence_sources(evidence_id),
    evidence_quote          TEXT,
    announced_date          DATE,
    start_date              DATE,
    end_date                DATE,
    last_verified_date      DATE,
    stale_after_date        DATE,
    relationship_status     TEXT DEFAULT 'active_confirmed',
    confidence_score        INTEGER,
    notes                   TEXT,
    created_at              TIMESTAMPTZ DEFAULT NOW(),
    updated_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_approved_source          ON approved_relationships (source_company_id);
CREATE INDEX IF NOT EXISTS idx_approved_target          ON approved_relationships (target_company_id);
CREATE INDEX IF NOT EXISTS idx_approved_status          ON approved_relationships (relationship_status);

-- ── relationship_events ──────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS relationship_events (
    event_id                SERIAL PRIMARY KEY,
    relationship_id         INTEGER REFERENCES approved_relationships(relationship_id),
    event_type              TEXT NOT NULL,
    event_date              DATE DEFAULT CURRENT_DATE,
    evidence_id             INTEGER REFERENCES evidence_sources(evidence_id),
    event_notes             TEXT,
    created_at              TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_events_relationship_id   ON relationship_events (relationship_id);

-- Trump statement mentions table
CREATE TABLE IF NOT EXISTS trump_mentions (
    mention_id          SERIAL PRIMARY KEY,
    evidence_id         INTEGER REFERENCES evidence_sources(evidence_id),
    company_id          INTEGER REFERENCES companies(company_id),
    company_name_raw    TEXT NOT NULL,
    ticker_mentioned    TEXT,
    sentiment           TEXT,   -- positive / negative / neutral / threat / warning / praise
    impact_type         TEXT,   -- tariff / deal / praise / ban / investigation / contract / criticism / executive_order
    ai_related          BOOLEAN DEFAULT false,
    statement_date      DATE,
    headline            TEXT,
    key_quote           TEXT,
    impact_summary      TEXT,
    created_at          TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_trump_mentions_company   ON trump_mentions(company_id);
CREATE INDEX IF NOT EXISTS idx_trump_mentions_date      ON trump_mentions(statement_date);
CREATE INDEX IF NOT EXISTS idx_trump_mentions_sentiment ON trump_mentions(sentiment);
