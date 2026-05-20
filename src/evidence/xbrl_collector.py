"""
Collect SEC EDGAR XBRL company facts — segment names, subsidiaries,
and revenue breakdowns that reveal AI-related business relationships.
"""
import os
import sys
import time
import json
from datetime import date

import requests
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

XBRL_BASE     = "https://data.sec.gov/api/xbrl"
REQUEST_DELAY = 1.5
SOURCE_RELIABILITY = 85   # structured SEC data — high reliability

# XBRL concepts that reveal business relationships
RELATIONSHIP_CONCEPTS = [
    "us-gaap/RevenueFromContractWithCustomerExcludingAssessedTax",
    "us-gaap/SegmentReportingDisclosureTextBlock",
    "us-gaap/BusinessAcquisitionNameOfAcquiredEntity",
    "us-gaap/ConcentrationRiskPercentage1",
    "us-gaap/RelatedPartyTransactionAmountsOfTransaction",
]


def _edgar_headers() -> dict:
    user_agent = os.environ.get("SEC_USER_AGENT", "AI-Graph contact@example.com")
    return {"User-Agent": user_agent, "Accept": "application/json"}


def _fetch(url: str) -> dict | None:
    headers = _edgar_headers()
    time.sleep(REQUEST_DELAY)
    try:
        resp = requests.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        return resp.json()
    except Exception as exc:
        print(f"  [xbrl] WARNING: {exc}")
        return None


def _get_company_facts(cik: str) -> dict | None:
    padded = cik.lstrip("0").zfill(10)
    url = f"{XBRL_BASE}/companyfacts/CIK{padded}.json"
    print(f"  [xbrl] fetching company facts: {url}")
    return _fetch(url)


def _extract_relationship_text(facts: dict, ticker: str) -> str:
    """
    Pull segment names, acquisition targets, concentration disclosures,
    and revenue labels from the XBRL facts JSON and build a readable summary.
    """
    lines = [f"XBRL Structured Data Summary for {ticker}", "=" * 50]

    us_gaap = facts.get("facts", {}).get("us-gaap", {})
    dei     = facts.get("facts", {}).get("dei", {})

    # Entity name and SIC
    entity_name = facts.get("entityName", ticker)
    lines.append(f"Entity: {entity_name}")

    # Segment / revenue labels — these often name customers/geographies
    for concept_name, concept_data in us_gaap.items():
        label = concept_data.get("label") or ""
        if any(kw in label.lower() for kw in
               ["segment", "customer", "geography", "region", "product", "service", "partner"]):
            units = concept_data.get("units", {})
            # Get most recent values
            for unit_key, unit_vals in units.items():
                if not isinstance(unit_vals, list):
                    continue
                recent = sorted(unit_vals, key=lambda x: x.get("end", ""), reverse=True)[:3]
                for val in recent:
                    end_date = val.get("end", "")
                    form     = val.get("form", "")
                    value    = val.get("val", "")
                    if end_date and value:
                        lines.append(
                            f"[{form}] {label} ({end_date}): {value} {unit_key}"
                        )
            if len(lines) > 200:
                break

    # Acquisition targets from dei namespace
    acquiree = dei.get("BusinessAcquisitionNameOfAcquiredEntity", {})
    if acquiree:
        units = acquiree.get("units", {})
        for vals in units.values():
            for v in vals[:5]:
                lines.append(f"[Acquisition] Target: {v.get('val', '')} ({v.get('end', '')})")

    # Concentration risk (names major customers as a percentage)
    concentration = us_gaap.get("ConcentrationRiskPercentage1", {})
    if concentration:
        for unit_key, vals in concentration.get("units", {}).items():
            for v in sorted(vals, key=lambda x: x.get("end",""), reverse=True)[:5]:
                desc = v.get("description", "") or v.get("label", "")
                lines.append(
                    f"[Concentration] {desc}: {v.get('val','')}% ({v.get('end','')})"
                )

    # Related party transactions
    rpt = us_gaap.get("RelatedPartyTransactionAmountsOfTransaction", {})
    if rpt:
        for unit_key, vals in rpt.get("units", {}).items():
            for v in sorted(vals, key=lambda x: x.get("end",""), reverse=True)[:5]:
                lines.append(
                    f"[Related Party] {v.get('description','')}: {v.get('val','')} "
                    f"{unit_key} ({v.get('end','')})"
                )

    return "\n".join(lines)[:50_000]


def collect_xbrl_for_company(company_id: int, ticker: str, cik: str, conn) -> list[int]:
    """
    Fetch SEC XBRL company facts, build a structured text summary,
    and save to evidence_sources. Returns list of evidence_ids created.
    """
    INSERT_SQL = """
    INSERT INTO evidence_sources (
        company_id, source_type, source_title, source_url,
        source_date, filing_type, published_date, retrieved_date,
        source_reliability_score, summary
    ) VALUES (
        %(company_id)s, 'XBRL', %(source_title)s, %(source_url)s,
        CURRENT_DATE, 'XBRL', CURRENT_DATE, CURRENT_DATE,
        %(source_reliability_score)s, %(summary)s
    )
    ON CONFLICT DO NOTHING
    RETURNING evidence_id;
    """

    padded = cik.lstrip("0").zfill(10)
    source_url = f"{XBRL_BASE}/companyfacts/CIK{padded}.json"

    facts = _get_company_facts(cik)
    if not facts:
        print(f"  [xbrl] no facts retrieved for {ticker}")
        return []

    text = _extract_relationship_text(facts, ticker)
    if not text.strip():
        print(f"  [xbrl] empty summary for {ticker}")
        return []

    params = {
        "company_id":               company_id,
        "source_title":             f"{ticker} XBRL Company Facts",
        "source_url":               source_url,
        "source_reliability_score": SOURCE_RELIABILITY,
        "summary":                  text,
    }

    evidence_ids = []
    with get_cursor(conn) as cur:
        cur.execute(INSERT_SQL, params)
        row = cur.fetchone()
        if row:
            evidence_ids.append(row["evidence_id"])
        conn.commit()

    print(f"  [xbrl] saved {len(evidence_ids)} XBRL evidence record for {ticker} "
          f"({len(text):,} chars)")
    return evidence_ids
