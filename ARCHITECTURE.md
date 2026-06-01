# AI Relationship Graph — Architecture

## System Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                        Data Sources                                  │
│                                                                      │
│  SEC EDGAR  ──────►  10-K / 10-Q / 8-K filings (HTML, iXBRL)       │
│  SEC EDGAR  ──────►  XBRL company facts (segments, customers)        │
│  Yahoo Finance ───►  RSS news headlines (AI-keyword filtered)        │
│  Google News ─────►  RSS Trump × company mentions                    │
└────────────────────────────────┬────────────────────────────────────┘
                                 │
                    ▼  collect_*_for_company()
┌────────────────────────────────────────────────────────────────────┐
│                   evidence_sources (PostgreSQL)                      │
│  source_type: SEC_10K | SEC_10Q | SEC_8K | NEWS | XBRL | TRUMP     │
│  summary: extracted text (up to 60 000 chars)                       │
└────────────────────────────────┬───────────────────────────────────┘
                                 │
                    ▼  DeepSeek API (deepseek-chat, T=0)
┌────────────────────────────────────────────────────────────────────┐
│              relationship_candidates  +  trump_mentions             │
│  extractor.py → company relationships with type/theme/score/quote  │
│  trump_extractor.py → sentiment, impact_type, ai_related per co.   │
└────────────────────────────────┬───────────────────────────────────┘
                                 │
                    ▼  validate_candidate() × 8 rules + freshness
┌────────────────────────────────────────────────────────────────────┐
│             approved_relationships  +  relationship_events          │
│  confidence_score = raw_score × freshness_factor                   │
│  relationship_status = 'active_confirmed'                           │
└────────────────────────────────┬───────────────────────────────────┘
                                 │
                    ▼  build_graph() / export_pyvis_html()
┌────────────────────────────────────────────────────────────────────┐
│          NetworkX DiGraph  →  pyvis HTML  →  Streamlit Tab          │
│  Nodes: core companies + discovered external companies              │
│  Edges: approved relationships (coloured by confidence)             │
└────────────────────────────────────────────────────────────────────┘
```

## Data Flow

### 1. Evidence Collection

Three parallel evidence streams per company:

| Module | Source | Format | Reliability |
|---|---|---|---|
| `sec_collector.py` | SEC EDGAR | HTML/iXBRL filing text | 80–90 |
| `news_collector.py` | Yahoo Finance RSS | Headline + description | 60 |
| `xbrl_collector.py` | SEC EDGAR XBRL API | Structured JSON facts | 85 |

Trump watch is company-independent:

| Module | Source | Queries |
|---|---|---|
| `trump_collector.py` | Google News RSS | 8 query templates |

### 2. LLM Extraction

```
evidence_sources.summary
        │
        ▼  _build_prompt(source_company, text)
  DeepSeek "deepseek-chat"
        │
        ▼  JSON array
  [{ target_company_name, relationship_type, ai_theme,
     direct_or_indirect, evidence_quote, confidence_score, reasoning }]
        │
        ▼  save_candidates()
  relationship_candidates (status='candidate')
```

Trump extraction follows the same pattern but outputs to `trump_mentions`.

### 3. Validation & Promotion

```
relationship_candidates (status='candidate')
        │
        ▼  validate_candidate() — 8 rules
     pass?──── No ──► status='rejected'
        │
       Yes
        │
        ▼  compute_confidence_score(base, age_months, raw)
  approved_relationships (status='active_confirmed')
        +  relationship_events (event_type='confirmed')
        +  relationship_candidates (status='approved')
```

### 4. Graph Construction

```
companies (active_flag=true)  →  nodes (core)
approved_relationships        →  directed edges
unknown targets               →  nodes (discovered, amber)
        │
        ▼  export_pyvis_html()
  output/graph.html (interactive, dark background)
```

## Key Design Decisions

**DeepSeek over Anthropic/OpenAI**: uses the OpenAI-compatible endpoint via the `openai` Python SDK. Only `DEEPSEEK_API_KEY` and `base_url` differ from a standard OpenAI integration. Swap to Claude by changing `_get_client()` and `MODEL`.

**`evidence.summary` as extraction input**: the full filing text is stored in the `summary` column (up to 60 000 chars). The extractor reads from this column, so evidence collection and extraction are decoupled.

**Freshness scoring**: LLM confidence scores are degraded for older evidence. A 90-scored relationship from 18-month-old filings becomes 58 (× 0.65), naturally deprioritising stale signals.

**External company nodes**: when an approved relationship points to a company not in the Core 10, the graph builder creates a synthetic `ext::<name>` node coloured amber. This allows the graph to grow organically as the pipeline runs.

**`ON CONFLICT DO NOTHING`**: all evidence inserts are idempotent. Re-running the pipeline won't create duplicate evidence rows (though candidates may be re-extracted if evidence was previously skipped).

## Database Indexes

```sql
-- Fast lookups for the pipeline hot path
idx_companies_ticker           ON companies (ticker)
idx_evidence_company_id        ON evidence_sources (company_id)
idx_candidates_source_company  ON relationship_candidates (source_company_id)
idx_candidates_status          ON relationship_candidates (candidate_status)
idx_approved_source            ON approved_relationships (source_company_id)
idx_approved_target            ON approved_relationships (target_company_id)
idx_approved_status            ON approved_relationships (relationship_status)
idx_trump_mentions_company     ON trump_mentions (company_id)
idx_trump_mentions_date        ON trump_mentions (statement_date)
idx_trump_mentions_sentiment   ON trump_mentions (sentiment)
```

## Technology Stack

| Layer | Technology |
|---|---|
| Language | Python 3.11 |
| Database | PostgreSQL 15 |
| DB driver | psycopg2-binary + RealDictCursor |
| LLM | DeepSeek `deepseek-chat` via openai SDK |
| HTTP | requests |
| Graph | NetworkX 3 (DiGraph) + pyvis |
| Dashboard | Streamlit + pandas |
| Infrastructure | Docker Compose or Homebrew PostgreSQL |

## Rate Limiting

- SEC EDGAR: 1.2 s delay between requests (EDGAR policy)
- XBRL API: 1.5 s delay
- Yahoo Finance RSS: 1.0 s delay
- Google News RSS: 1.2 s delay
- DeepSeek API: no explicit delay; uses `temperature=0` for deterministic output

## Extending the Pipeline

**Add a new company**: add an entry to `CORE_COMPANIES` in `src/universe/seed.py` with `company_name`, `ticker`, `exchange`, `sector`, `subsector`, `ai_layer`, and `cik`.

**Add a new evidence source**: create `src/evidence/<name>_collector.py` with a `collect_<name>_for_company(company_id, ticker, conn)` function that inserts rows into `evidence_sources` and returns `[evidence_id, ...]`. Wire it into `scripts/run_pipeline.py`.

**Add a new relationship type**: update `VALID_RELATIONSHIP_TYPES` in both `src/extraction/extractor.py` and `src/validation/validator.py` (they must stay in sync).

**Switch LLM provider**: change `_get_client()` and `MODEL` in `extractor.py` and `trump_extractor.py`. The prompt and JSON parsing logic are provider-agnostic.
