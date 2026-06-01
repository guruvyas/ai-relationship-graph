"""
Collect Trump statements and news about Trump + companies from Google News RSS.
Covers tariffs, deals, criticism, AI policy, executive orders — anything market-relevant.
"""
import os, re, sys, time
import xml.etree.ElementTree as ET
from datetime import datetime, date

import requests
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from src.db.connection import get_cursor

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
REQUEST_DELAY   = 1.2
MAX_PER_QUERY   = 15
SOURCE_RELIABILITY = 65

# Query templates — cast wide net for Trump + business/AI statements
TRUMP_QUERIES = [
    "trump+company+tariff",
    "trump+AI+technology+company",
    "trump+nvidia+microsoft+amazon+google",
    "trump+chip+semiconductor+trade",
    "trump+executive+order+technology",
    "trump+deal+investment+company",
    "trump+ban+sanction+company",
    "trump+china+tech+trade",
]


def _fetch_rss(query: str) -> list[dict]:
    url = GOOGLE_NEWS_RSS.format(query=query)
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.text)
    except Exception as exc:
        print(f"  [trump] WARNING: RSS fetch failed for [{query}]: {exc}")
        return []

    items = []
    for item in root.iter("item"):
        title   = (item.findtext("title") or "").strip()
        link    = (item.findtext("link") or "").strip()
        desc    = re.sub(r"<[^>]+>", " ", item.findtext("description") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()

        pub_date = None
        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
            try:
                pub_date = datetime.strptime(pub_raw, fmt).date()
                break
            except ValueError:
                continue

        # Must mention Trump
        combined = (title + " " + desc).lower()
        if "trump" not in combined:
            continue

        items.append({
            "title":    title,
            "url":      link,
            "summary":  f"{title}. {desc}"[:4000],
            "pub_date": pub_date,
        })
        if len(items) >= MAX_PER_QUERY:
            break

    return items


def collect_trump_statements(conn) -> list[int]:
    """
    Fetch Trump-related news across all queries, deduplicate by URL,
    save to evidence_sources with source_type='TRUMP', return evidence_ids.
    """
    INSERT_SQL = """
    INSERT INTO evidence_sources (
        company_id, source_type, source_title, source_url,
        source_date, filing_type, published_date, retrieved_date,
        source_reliability_score, summary
    ) VALUES (
        NULL, 'TRUMP', %(source_title)s, %(source_url)s,
        %(source_date)s, 'NEWS', %(source_date)s, CURRENT_DATE,
        %(source_reliability_score)s, %(summary)s
    )
    ON CONFLICT DO NOTHING
    RETURNING evidence_id;
    """

    seen_urls = set()
    all_articles = []

    for query in TRUMP_QUERIES:
        time.sleep(REQUEST_DELAY)
        articles = _fetch_rss(query)
        for a in articles:
            if a["url"] not in seen_urls:
                seen_urls.add(a["url"])
                all_articles.append(a)

    print(f"  [trump] {len(all_articles)} unique articles collected across {len(TRUMP_QUERIES)} queries")

    evidence_ids = []
    with get_cursor(conn) as cur:
        for a in all_articles:
            cur.execute(INSERT_SQL, {
                "source_title":             a["title"][:500],
                "source_url":               a["url"],
                "source_date":              a["pub_date"],
                "source_reliability_score": SOURCE_RELIABILITY,
                "summary":                  a["summary"],
            })
            row = cur.fetchone()
            if row:
                evidence_ids.append(row["evidence_id"])
        conn.commit()

    print(f"  [trump] saved {len(evidence_ids)} new evidence records")
    return evidence_ids
