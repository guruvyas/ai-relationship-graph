"""Collect Yahoo Finance news headlines and articles as evidence."""
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, date

import requests
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

YAHOO_RSS_URL   = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US"
REQUEST_DELAY   = 1.0
MAX_ITEMS       = 10
SOURCE_RELIABILITY = 60   # reputable financial news


def _fetch_rss(ticker: str) -> list[dict]:
    """Fetch Yahoo Finance RSS and return list of {title, url, summary, pub_date}."""
    url = YAHOO_RSS_URL.format(ticker=ticker)
    headers = {"User-Agent": os.environ.get("SEC_USER_AGENT", "AI-Graph contact@example.com")}
    try:
        resp = requests.get(url, headers=headers, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as exc:
        print(f"  [news] WARNING: could not fetch RSS for {ticker}: {exc}")
        return []

    try:
        root = ET.fromstring(resp.text)
    except ET.ParseError as exc:
        print(f"  [news] WARNING: RSS parse error for {ticker}: {exc}")
        return []

    ns = {"dc": "http://purl.org/dc/elements/1.1/"}
    items = []
    for item in root.iter("item"):
        title   = (item.findtext("title") or "").strip()
        link    = (item.findtext("link") or "").strip()
        desc    = (item.findtext("description") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()

        # Parse date
        pub_date = None
        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z"):
            try:
                pub_date = datetime.strptime(pub_raw, fmt).date()
                break
            except ValueError:
                continue

        # Clean HTML from description
        desc = re.sub(r"<[^>]+>", " ", desc)
        desc = re.sub(r"\s{2,}", " ", desc).strip()

        # Only keep AI/data center relevant articles
        combined = (title + " " + desc).lower()
        ai_keywords = [
            "nvidia", "ai ", "artificial intelligence", "data center", "gpu",
            "cloud", "chip", "semiconductor", "inference", "training",
            "partnership", "contract", "agreement", "supply", "customer",
            "deal", "acquisition", "invest", "infrastructure", "server",
        ]
        if not any(kw in combined for kw in ai_keywords):
            continue

        items.append({
            "title": title,
            "url": link,
            "summary": f"{title}. {desc}"[:5000],
            "pub_date": pub_date,
        })

        if len(items) >= MAX_ITEMS:
            break

    return items


def collect_news_for_company(company_id: int, ticker: str, conn) -> list[int]:
    """
    Fetch Yahoo Finance news for a ticker, save AI-relevant articles to evidence_sources.
    Returns list of evidence_ids created.
    """
    INSERT_SQL = """
    INSERT INTO evidence_sources (
        company_id, source_type, source_title, source_url,
        source_date, filing_type, published_date, retrieved_date,
        source_reliability_score, summary
    ) VALUES (
        %(company_id)s, 'NEWS', %(source_title)s, %(source_url)s,
        %(source_date)s, 'NEWS', %(source_date)s, CURRENT_DATE,
        %(source_reliability_score)s, %(summary)s
    )
    ON CONFLICT DO NOTHING
    RETURNING evidence_id;
    """

    print(f"  [news] fetching Yahoo Finance RSS for {ticker} …")
    time.sleep(REQUEST_DELAY)
    articles = _fetch_rss(ticker)

    if not articles:
        print(f"  [news] no relevant articles found for {ticker}")
        return []

    evidence_ids = []
    with get_cursor(conn) as cur:
        for article in articles:
            params = {
                "company_id":              company_id,
                "source_title":            article["title"][:500],
                "source_url":              article["url"],
                "source_date":             article["pub_date"],
                "source_reliability_score": SOURCE_RELIABILITY,
                "summary":                 article["summary"],
            }
            cur.execute(INSERT_SQL, params)
            row = cur.fetchone()
            if row:
                evidence_ids.append(row["evidence_id"])
        conn.commit()

    print(f"  [news] saved {len(evidence_ids)} articles for {ticker}")
    return evidence_ids
