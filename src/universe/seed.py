"""Seed the Core 10 AI companies into the companies table."""
import sys
import os

# Allow running as a script from the project root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_conn, get_cursor

CORE_COMPANIES = [
    {
        "company_name": "NVIDIA",
        "ticker": "NVDA",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Semiconductors",
        "ai_layer": "GPU / AI Accelerator",
        "cik": "0001045810",
    },
    {
        "company_name": "Microsoft",
        "ticker": "MSFT",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Cloud/Software",
        "ai_layer": "AI Cloud / LLM Platform",
        "cik": "0000789019",
    },
    {
        "company_name": "Amazon",
        "ticker": "AMZN",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Cloud/E-commerce",
        "ai_layer": "AI Cloud / AWS",
        "cik": "0001018724",
    },
    {
        "company_name": "Alphabet",
        "ticker": "GOOGL",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Cloud/AI",
        "ai_layer": "AI Cloud / TPU / LLM",
        "cik": "0001652044",
    },
    {
        "company_name": "Meta Platforms",
        "ticker": "META",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Social/AI",
        "ai_layer": "AI Training Infrastructure",
        "cik": "0001326801",
    },
    {
        "company_name": "Oracle",
        "ticker": "ORCL",
        "exchange": "NYSE",
        "sector": "Technology",
        "subsector": "Cloud/Database",
        "ai_layer": "AI Cloud / GPU Cloud",
        "cik": "0001341439",
    },
    {
        "company_name": "Advanced Micro Devices",
        "ticker": "AMD",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Semiconductors",
        "ai_layer": "AI Accelerator Alternative",
        "cik": "0000002488",
    },
    {
        "company_name": "Broadcom",
        "ticker": "AVGO",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Semiconductors",
        "ai_layer": "Custom AI Silicon / Networking",
        "cik": "0001730168",
    },
    {
        "company_name": "Super Micro Computer",
        "ticker": "SMCI",
        "exchange": "NASDAQ",
        "sector": "Technology",
        "subsector": "Hardware",
        "ai_layer": "AI Servers / Rack-Scale Systems",
        "cik": "0001375365",
    },
    {
        "company_name": "Dell Technologies",
        "ticker": "DELL",
        "exchange": "NYSE",
        "sector": "Technology",
        "subsector": "Hardware",
        "ai_layer": "Enterprise AI Servers / AI Factory",
        "cik": "0001571996",
    },
]

UPSERT_SQL = """
INSERT INTO companies (
    company_name, ticker, exchange, country, sector, subsector,
    ai_layer, cik, public_private_status, active_flag
)
VALUES (
    %(company_name)s, %(ticker)s, %(exchange)s, 'US', %(sector)s,
    %(subsector)s, %(ai_layer)s, %(cik)s, 'public', true
)
ON CONFLICT (ticker) DO UPDATE SET
    company_name    = EXCLUDED.company_name,
    exchange        = EXCLUDED.exchange,
    sector          = EXCLUDED.sector,
    subsector       = EXCLUDED.subsector,
    ai_layer        = EXCLUDED.ai_layer,
    cik             = EXCLUDED.cik,
    updated_at      = NOW()
RETURNING company_id, ticker;
"""


def seed_companies(conn=None) -> list[dict]:
    """Insert / upsert Core 10 companies. Returns list of {company_id, ticker}."""
    close_conn = conn is None
    if conn is None:
        conn = get_conn()

    results = []
    with get_cursor(conn) as cur:
        for company in CORE_COMPANIES:
            cur.execute(UPSERT_SQL, company)
            row = cur.fetchone()
            results.append(dict(row))
            print(f"  [seed] upserted {row['ticker']:6s}  (id={row['company_id']})")
        conn.commit()

    if close_conn:
        conn.close()

    print(f"\n[seed] Done — {len(results)} companies in universe.")
    return results


if __name__ == "__main__":
    print("[seed] Seeding Core 10 AI companies …")
    seed_companies()
