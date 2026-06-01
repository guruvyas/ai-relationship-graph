# AI Relationship Graph — Developer Guide

## Project Overview

End-to-end pipeline that maps AI supply-chain relationships between public companies.
It collects evidence from SEC EDGAR, Yahoo Finance news, and Trump-watch news, runs LLM
extraction via the DeepSeek API, validates candidates, and renders an interactive graph
in a Streamlit dashboard.

## Quick Start

```bash
# 1. Start the database (choose one)
make up                          # starts local Homebrew PostgreSQL 15
# OR: docker compose up -d      # starts Docker PostgreSQL + pgAdmin

# 2. Apply schema
psql $DATABASE_URL -f schema/init.sql

# 3. Copy env and fill in keys
cp .env.example .env
# Edit .env: DATABASE_URL, DEEPSEEK_API_KEY, SEC_USER_AGENT

# 4. Activate venv and install deps
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 5. Run pipeline (NVDA + MSFT by default)
make pipeline

# 6. Open dashboard
make dashboard                   # → http://localhost:8501
```

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `DATABASE_URL` | Yes | `postgresql://ai_graph:ai_graph_pass@localhost:5432/ai_graph` |
| `DEEPSEEK_API_KEY` | Yes | DeepSeek API key for LLM extraction |
| `SEC_USER_AGENT` | Yes | `"Your Name your@email.com"` (required by SEC EDGAR) |

## Makefile Targets

| Target | Command | Description |
|---|---|---|
| `make up` | `brew services start postgresql@15` | Start local Postgres |
| `make down` | `brew services stop postgresql@15` | Stop local Postgres |
| `make seed` | `python src/universe/seed.py` | Upsert Core 10 companies |
| `make pipeline` | `run_pipeline.py` | Run for NVDA + MSFT (default) |
| `make pipeline-all` | `run_pipeline.py --all` | Run for all 10 companies |
| `make dashboard` | `streamlit run src/dashboard/app.py` | Launch Streamlit on :8501 |

## Pipeline Stages

The pipeline (`scripts/run_pipeline.py`) runs 7 sequential steps:

```
Step 1  seed_companies()               → upsert Core 10 into companies table
Step 2  collect_evidence_for_company() → SEC EDGAR (10-K, 10-Q, 8-K + EX-99.1)
        collect_news_for_company()     → Yahoo Finance RSS (AI-relevant only)
        collect_xbrl_for_company()     → SEC XBRL company facts (segments, customers)
Step 3  extract_and_save_for_company() → DeepSeek API → relationship_candidates
Step 4  promote_candidates()           → validate 8 rules, score with freshness
Step 4b collect_trump_statements()     → Google News RSS for Trump + business
        run_trump_extraction()         → DeepSeek → trump_mentions table
Step 5  promote_candidates()           → approved_relationships + events
Step 6  build_graph() / export_pyvis_html() → output/graph.html
Step 7  summary print
```

### CLI flags

```bash
python scripts/run_pipeline.py              # NVDA + MSFT (default)
python scripts/run_pipeline.py --all        # all 10 companies
python scripts/run_pipeline.py --ticker AMD # single company
```

## Module Map

```
src/
  db/
    connection.py       get_conn(), get_cursor() — psycopg2 + RealDictCursor
  universe/
    seed.py             CORE_COMPANIES list + seed_companies()
  evidence/
    sec_collector.py    SEC EDGAR 10-K/10-Q/8-K + EX-99.1 exhibit fetcher
    news_collector.py   Yahoo Finance RSS (AI-keyword filtered)
    xbrl_collector.py   SEC XBRL company facts → segment/customer text
    trump_collector.py  Google News RSS for Trump + company mentions
  extraction/
    extractor.py        DeepSeek API → relationship_candidates (per company)
    trump_extractor.py  DeepSeek API → trump_mentions (per Trump article)
  validation/
    validator.py        8-rule validation + freshness scoring → promotion
  graph/
    graph_builder.py    NetworkX DiGraph + pyvis HTML export
  dashboard/
    app.py              Streamlit 5-tab UI
scripts/
  run_pipeline.py       Orchestration entry point
schema/
  init.sql              All DDL (companies, evidence_sources, relationship_candidates,
                        approved_relationships, relationship_events, trump_mentions)
output/
  graph.html            Generated pyvis graph (gitignored)
```

## Database Schema (6 tables)

| Table | Purpose |
|---|---|
| `companies` | Core 10 AI companies universe |
| `evidence_sources` | All collected evidence (SEC, news, XBRL, Trump) |
| `relationship_candidates` | LLM-extracted candidates awaiting validation |
| `approved_relationships` | Validated, scored relationships |
| `relationship_events` | Audit log of promotions and changes |
| `trump_mentions` | Trump company mentions with sentiment + impact type |

## LLM Extraction (DeepSeek)

Uses the OpenAI-compatible DeepSeek API (`deepseek-chat` model, `temperature=0`).

**Relationship extractor** (`src/extraction/extractor.py`):
- Input: evidence `summary` text from `evidence_sources`
- Output: JSON array of candidates with `relationship_type`, `ai_theme`, `confidence_score`, `evidence_quote`
- Valid relationship types: Customer, Supplier, Strategic partner, Cloud provider, Chip supplier, Data center operator, Power provider, etc.
- Valid AI themes: AI accelerators, GPUs, Custom AI silicon, Hyperscale data centers, etc.

**Trump extractor** (`src/extraction/trump_extractor.py`):
- Input: Trump news article text
- Output: JSON array of company mentions with `sentiment`, `impact_type`, `ai_related`, `key_quote`
- Valid sentiments: positive, negative, neutral, threat, warning, praise
- Valid impact types: tariff, deal, ban, investigation, contract, executive_order, sanction, trade_war, etc.

## Validation Rules

`src/validation/validator.py` applies 8 rules before promoting a candidate:

1. `source_company_id` must be set
2. `target_company_name` must not be empty
3. `relationship_type` must be in the approved vocabulary
4. `ai_theme` must be set
5. `evidence_id` must be set
6. `confidence_score` ≥ 40
7. `candidate_status` must not be `'rejected'`
8. `evidence_quote` must not be empty

**Freshness scoring**: final score = `raw_score × freshness_factor`
- 0–6 months old → 1.00
- 6–12 months → 0.85
- 12–24 months → 0.65
- 24+ months → 0.40

## Graph & Dashboard

- **Graph**: directed NetworkX `DiGraph`; nodes = companies (core + discovered external), edges = approved relationships
- **Node colour**: by sector (Technology=blue, Energy=green, etc.); discovered companies = amber
- **Edge colour**: confidence ≥ 75 = green, ≥ 50 = yellow, < 50 = red
- **Export**: pyvis interactive HTML (`output/graph.html`)

**Dashboard tabs** (Streamlit, port 8501):
1. Companies — core universe with relationship counts
2. Relationships — filterable table (status, confidence range, type)
3. Graph — embedded pyvis HTML with stats + hub list
4. Evidence — all evidence sources per company
5. Trump Watch — daily Trump × company intelligence with charts and cards

## Core 10 Companies

NVDA, MSFT, AMZN, GOOGL, META, ORCL, AMD, AVGO, SMCI, DELL

## Docker (Alternative to Homebrew Postgres)

```bash
docker compose up -d        # starts postgres:15 on :5432 + pgAdmin on :5050
docker compose down         # stop
# pgAdmin: http://localhost:5050 (admin@ai-graph.local / admin)
```

The schema is auto-applied via `./schema/init.sql` mounted as an init script.

## Common Issues

- **`DATABASE_URL` not set** — copy `.env.example` to `.env`
- **`DEEPSEEK_API_KEY` not set** — candidates are skipped; evidence is still collected
- **Empty evidence** — check `SEC_USER_AGENT` is set (EDGAR blocks missing user-agent)
- **No relationships after pipeline** — run `make pipeline-all` to process more companies
- **Dashboard shows no graph** — run the pipeline first; graph is built from approved_relationships
