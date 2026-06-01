"""
run_pipeline.py — end-to-end AI Relationship Graph pipeline.

Usage:
  python scripts/run_pipeline.py              # NVDA + MSFT (default)
  python scripts/run_pipeline.py --all        # all 10 companies
  python scripts/run_pipeline.py --ticker AMD # single company
"""
import argparse
import os
import sys
from datetime import datetime

# Allow running from the project root
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.db.connection import get_conn, get_cursor
from src.universe.seed import seed_companies
from src.evidence.sec_collector import collect_evidence_for_company
from src.evidence.news_collector import collect_news_for_company
from src.evidence.xbrl_collector import collect_xbrl_for_company
from src.evidence.trump_collector import collect_trump_statements
from src.extraction.extractor import extract_and_save_for_company
from src.extraction.trump_extractor import run_trump_extraction
from src.validation.validator import promote_candidates
from src.graph.graph_builder import build_graph, get_graph_stats, export_pyvis_html


def ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def banner(msg: str):
    print(f"\n{'='*60}")
    print(f"[{ts()}] {msg}")
    print("="*60)


def get_companies_to_run(conn, args) -> list[dict]:
    """Return list of company dicts based on CLI flags."""
    with get_cursor(conn) as cur:
        if args.all:
            cur.execute("SELECT company_id, ticker, company_name, cik FROM companies ORDER BY company_id")
        elif args.ticker:
            cur.execute(
                "SELECT company_id, ticker, company_name, cik FROM companies WHERE UPPER(ticker) = UPPER(%s)",
                (args.ticker,),
            )
        else:
            # Default: NVDA and MSFT
            cur.execute(
                "SELECT company_id, ticker, company_name, cik FROM companies WHERE ticker IN ('NVDA','MSFT') ORDER BY ticker",
            )
        return [dict(r) for r in cur.fetchall()]


def run_pipeline(args):
    conn = get_conn()

    # ── Step 1: Seed universe ─────────────────────────────────────────────────
    banner("Step 1: Seed company universe")
    seed_companies(conn)

    # ── Step 2: Collect evidence ──────────────────────────────────────────────
    banner("Step 2: Collect evidence (SEC EDGAR)")
    companies = get_companies_to_run(conn, args)

    if not companies:
        print(f"  [pipeline] No companies found for the given filter.")
        if args.ticker:
            print(f"  [pipeline] Make sure ticker '{args.ticker}' exists in the DB.")
        return

    print(f"  [pipeline] Running for {len(companies)} company/companies: "
          f"{[c['ticker'] for c in companies]}")

    company_evidence_map: dict[str, list[int]] = {}

    for company in companies:
        ticker = company["ticker"]
        cik = company.get("cik")
        if not cik:
            print(f"  [pipeline] WARNING: {ticker} has no CIK — skipping evidence collection")
            company_evidence_map[ticker] = []
            continue

        print(f"\n  [pipeline] Collecting evidence for {ticker} (CIK={cik}) …")

        # SEC filings (10-K, 10-Q, 8-K)
        sec_ids = collect_evidence_for_company(
            company_id=company["company_id"], ticker=ticker, cik=cik, conn=conn,
        )

        # Yahoo Finance news
        news_ids = collect_news_for_company(
            company_id=company["company_id"], ticker=ticker, conn=conn,
        )

        # SEC XBRL structured facts
        xbrl_ids = collect_xbrl_for_company(
            company_id=company["company_id"], ticker=ticker, cik=cik, conn=conn,
        )

        evidence_ids = sec_ids + news_ids + xbrl_ids
        company_evidence_map[ticker] = evidence_ids
        print(f"  [pipeline] {ticker}: {len(evidence_ids)} total evidence records "
              f"(SEC={len(sec_ids)}, News={len(news_ids)}, XBRL={len(xbrl_ids)})")

    # ── Step 3: Extract relationship candidates ───────────────────────────────
    banner("Step 3: Extract relationship candidates (Claude API)")
    total_candidates = 0
    for company in companies:
        ticker = company["ticker"]
        evidence_ids = company_evidence_map.get(ticker, [])
        if not evidence_ids:
            print(f"  [pipeline] {ticker}: no evidence to extract from — skipping")
            continue

        print(f"\n  [pipeline] Extracting from {len(evidence_ids)} evidence records for {ticker} …")
        count = extract_and_save_for_company(
            company_id=company["company_id"],
            ticker=ticker,
            company_name=company["company_name"],
            evidence_ids=evidence_ids,
            conn=conn,
        )
        total_candidates += count
        print(f"  [pipeline] {ticker}: {count} candidates extracted")

    # ── Step 4: Validate and score ────────────────────────────────────────────
    banner("Step 4: Validate and score candidates")
    # Nothing to validate if Claude API is not configured
    with get_cursor(conn) as cur:
        cur.execute("SELECT COUNT(*) AS n FROM relationship_candidates WHERE candidate_status = 'candidate'")
        pending = cur.fetchone()["n"]
    print(f"  [pipeline] {pending} candidates pending validation")

    # ── Step 4b: Trump Watch ──────────────────────────────────────────────────
    banner("Step 4b: Trump Watch — collect & extract company mentions")
    trump_evidence_ids = collect_trump_statements(conn)
    trump_mentions = run_trump_extraction(trump_evidence_ids, conn)
    print(f"  [pipeline] Trump: {len(trump_evidence_ids)} articles → {trump_mentions} company mentions extracted")

    # ── Step 5: Promote candidates ────────────────────────────────────────────
    banner("Step 5: Promote candidates → approved_relationships")
    promoted, rejected = promote_candidates(conn)
    print(f"  [pipeline] Promoted: {promoted}  |  Rejected: {rejected}")

    # ── Step 6: Build graph ───────────────────────────────────────────────────
    banner("Step 6: Build graph and export stats")
    G = build_graph(conn)
    stats = get_graph_stats(G)

    output_dir = os.path.join(os.path.dirname(__file__), "..", "output")
    os.makedirs(output_dir, exist_ok=True)
    html_path = os.path.join(output_dir, "graph.html")
    export_pyvis_html(G, html_path)

    # ── Step 7: Summary ───────────────────────────────────────────────────────
    banner("Step 7: Pipeline summary")
    print(f"""
  Companies processed   : {len(companies)}
  Evidence records      : {sum(len(v) for v in company_evidence_map.values())}
  Candidates extracted  : {total_candidates}
  Candidates promoted   : {promoted}
  Candidates rejected   : {rejected}

  Graph nodes           : {stats['node_count']}
  Graph edges           : {stats['edge_count']}
  Graph density         : {stats['density']}
  Most connected        : {stats['most_connected_nodes'][0]['label'] if stats['most_connected_nodes'] else 'N/A'}

  Graph HTML export     : {os.path.abspath(html_path)}

  To launch the dashboard:
    make dashboard
    # or: streamlit run src/dashboard/app.py
""")
    conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run the AI Relationship Graph end-to-end pipeline."
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--all", action="store_true",
        help="Process all 10 companies in the universe",
    )
    group.add_argument(
        "--ticker", metavar="TICKER",
        help="Process a single company by ticker symbol (e.g. NVDA)",
    )
    args = parser.parse_args()
    run_pipeline(args)
