"""Collect SEC EDGAR filings as evidence for relationship extraction."""
import os
import re
import time
import sys
from datetime import datetime

import requests
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

EDGAR_BASE     = "https://data.sec.gov"
EDGAR_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
REQUEST_DELAY  = 1.2
MAX_TEXT_CHARS = 60_000
MAX_RETRIES    = 3

# 10-K sections we care about (Item 1 Business + Item 7 MD&A)
SECTION_PATTERNS = [
    (r'item\s+1[\.\s]+business', r'item\s+1a[\.\s]|item\s+2[\.\s]'),
    (r'item\s+7[\.\s]+management', r'item\s+7a[\.\s]|item\s+8[\.\s]'),
]


def _edgar_headers() -> dict:
    user_agent = os.environ.get("SEC_USER_AGENT", "AI-Graph-Prototype contact@example.com")
    return {"User-Agent": user_agent, "Accept": "application/json, text/html, */*"}


def _fetch_with_retry(url: str, as_json: bool = False, timeout: int = 30):
    headers = _edgar_headers()
    last_exc = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp.json() if as_json else resp.text
        except requests.RequestException as exc:
            last_exc = exc
            wait = 2 ** attempt
            print(f"  [edgar] attempt {attempt}/{MAX_RETRIES} failed: {exc}. Retrying in {wait}s …")
            time.sleep(wait)
    raise RuntimeError(f"Failed to fetch {url} after {MAX_RETRIES} attempts: {last_exc}")


def _extract_text(html: str) -> str:
    """
    Extract readable text from an iXBRL / HTML SEC filing.

    iXBRL documents embed XBRL context and unit declarations inside
    hidden <div> elements. Strip those first so the tag-removal pass
    does not produce thousands of chars of XBRL noise.
    """
    # 1. Remove hidden XBRL context/unit sections
    html = re.sub(
        r'<div[^>]*style\s*=\s*["\'][^"\']*display\s*:\s*none[^"\']*["\'][^>]*>.*?</div>',
        '', html, flags=re.DOTALL | re.IGNORECASE
    )
    # 2. Remove <script> and <style> blocks
    html = re.sub(r'<(script|style)[^>]*>.*?</\1>', '', html, flags=re.DOTALL | re.IGNORECASE)
    # 3. Strip remaining tags
    text = re.sub(r'<[^>]+>', ' ', html)
    # 4. Decode common HTML entities
    text = text.replace('&nbsp;', ' ').replace('&amp;', '&') \
               .replace('&lt;', '<').replace('&gt;', '>') \
               .replace('&#160;', ' ')
    text = re.sub(r'&[a-zA-Z0-9#]+;', ' ', text)
    # 5. Collapse whitespace
    text = re.sub(r'\s{2,}', ' ', text).strip()
    return text


def _find_exhibit_url(cik: str, acc_nodashes: str, exhibit_type: str = "EX-99.1") -> str | None:
    """
    Look up the EDGAR filing directory to find a specific exhibit.
    Returns the full URL of the exhibit document, or None.
    """
    raw_cik = cik.lstrip("0")
    # EDGAR filing index listing (HTML)
    index_url = f"{EDGAR_ARCHIVES}/{raw_cik}/{acc_nodashes}/"
    time.sleep(REQUEST_DELAY)
    try:
        html = _fetch_with_retry(index_url)
    except RuntimeError:
        return None

    # Find links like <a href="...ex99...htm"> associated with EX-99.1 label
    # The directory listing has rows: filename | type | description | size | date
    # Look for an href that appears near the exhibit type label
    pattern = re.compile(
        r'href="(/Archives/edgar/data/[^"]+\.htm)"[^>]*>[^<]*</a>[^<]*<[^>]*>[^<]*'
        + re.escape(exhibit_type.replace(".", r"\.")),
        re.IGNORECASE
    )
    # Simpler: find all hrefs in the page and match filenames with "ex99" in them
    hrefs = re.findall(r'href="(/Archives/edgar/data/[^"]+)"', html, re.IGNORECASE)
    for href in hrefs:
        lower = href.lower()
        if ('ex99' in lower or 'ex-99' in lower or 'exhibit99' in lower) and lower.endswith('.htm'):
            return f"https://www.sec.gov{href}"

    return None


def get_recent_filings(cik: str, form_types: list, count: int = 5) -> list[dict]:
    """Return up to `count` most-recent filings matching `form_types` for a CIK."""
    padded_cik = cik.lstrip("0").zfill(10)
    url = f"{EDGAR_BASE}/submissions/CIK{padded_cik}.json"
    print(f"  [edgar] fetching submission index: {url}")
    time.sleep(REQUEST_DELAY)

    data = _fetch_with_retry(url, as_json=True)
    recent       = data.get("filings", {}).get("recent", {})
    accessions   = recent.get("accessionNumber", [])
    forms        = recent.get("form", [])
    dates        = recent.get("filingDate", [])
    primary_docs = recent.get("primaryDocument", [])

    results = []
    raw_cik  = cik.lstrip("0")
    for acc, form, filing_date, primary_doc in zip(accessions, forms, dates, primary_docs):
        if form not in form_types:
            continue
        acc_nodashes = acc.replace("-", "")
        doc_url = f"{EDGAR_ARCHIVES}/{raw_cik}/{acc_nodashes}/{primary_doc}"
        results.append({
            "accession_number": acc,
            "acc_nodashes": acc_nodashes,
            "form_type": form,
            "filing_date": filing_date,
            "document_url": doc_url,
        })
        if len(results) >= count:
            break

    return results


def _extract_sections(text: str, form_type: str) -> str:
    """
    For 10-K/10-Q filings, pull out the Business and MD&A sections instead of
    the first N chars (which is mostly boilerplate cover page).
    Falls back to the first MAX_TEXT_CHARS chars if sections aren't found.
    """
    if form_type not in ("10-K", "10-Q"):
        return text[:MAX_TEXT_CHARS]

    lower = text.lower()
    chunks = []
    for start_pat, end_pat in SECTION_PATTERNS:
        m_start = re.search(start_pat, lower)
        if not m_start:
            continue
        # Skip table-of-contents occurrences — look for the second match
        m_start2 = re.search(start_pat, lower[m_start.end():])
        section_start = (m_start2.start() + m_start.end()) if m_start2 else m_start.start()

        m_end = re.search(end_pat, lower[section_start + 100:])
        section_end = (section_start + 100 + m_end.start()) if m_end else section_start + 25_000

        chunks.append(text[section_start:section_end][:25_000])

    if chunks:
        return "\n\n".join(chunks)[:MAX_TEXT_CHARS]
    return text[:MAX_TEXT_CHARS]


def fetch_filing_text(filing_url: str, form_type: str = "") -> str:
    """Download a filing, extract readable text, return targeted sections."""
    print(f"  [edgar] fetching filing text: {filing_url[:90]}…")
    time.sleep(REQUEST_DELAY)
    raw = _fetch_with_retry(filing_url)
    clean = _extract_text(raw)
    return _extract_sections(clean, form_type)


def collect_evidence_for_company(company_id: int, ticker: str, cik: str, conn) -> list[int]:
    """
    Collect recent 10-K and 8-K filings, persist to evidence_sources, return evidence_ids.

    For 8-K earnings releases (items 2.02 / 9.01), prefers the EX-99.1 press release
    exhibit which contains the actual financial narrative rather than the iXBRL wrapper.
    """
    INSERT_SQL = """
    INSERT INTO evidence_sources (
        company_id, source_type, source_title, source_url,
        source_date, filing_type, published_date, retrieved_date,
        source_reliability_score, summary
    ) VALUES (
        %(company_id)s, %(source_type)s, %(source_title)s, %(source_url)s,
        %(source_date)s, %(filing_type)s, %(published_date)s, CURRENT_DATE,
        %(source_reliability_score)s, %(summary)s
    )
    ON CONFLICT DO NOTHING
    RETURNING evidence_id;
    """

    evidence_ids = []
    filings = get_recent_filings(cik, form_types=["10-K", "10-Q", "8-K"], count=10)

    collected = {"10-K": 0, "10-Q": 0, "8-K": 0}
    MAX_PER_TYPE = {"10-K": 1, "10-Q": 2, "8-K": 3}

    for filing in filings:
        form_type = filing["form_type"]
        if collected.get(form_type, 0) >= MAX_PER_TYPE.get(form_type, 3):
            continue

        # For 8-Ks, try to find the EX-99.1 press release (richer content)
        doc_url = filing["document_url"]
        if form_type == "8-K":
            exhibit_url = _find_exhibit_url(cik, filing["acc_nodashes"], "EX-99.1")
            if exhibit_url:
                print(f"  [edgar] found EX-99.1 exhibit for {ticker}: {exhibit_url[:80]}…")
                doc_url = exhibit_url

        try:
            text = fetch_filing_text(doc_url, form_type=form_type)
        except RuntimeError as exc:
            print(f"  [edgar] WARNING: could not fetch {doc_url}: {exc}")
            text = ""

        if not text.strip():
            print(f"  [edgar] WARNING: empty text for {ticker} {form_type} — skipping")
            continue

        filing_date_str = filing["filing_date"]
        try:
            filing_date = datetime.strptime(filing_date_str, "%Y-%m-%d").date()
        except ValueError:
            filing_date = None

        reliability = {"10-K": 90, "10-Q": 85, "8-K": 80}.get(form_type, 75)
        source_type = {"10-K": "SEC_10K", "10-Q": "SEC_10Q", "8-K": "SEC_8K"}.get(form_type, "SEC_OTHER")
        title = f"{ticker} {form_type} filed {filing_date_str}"

        params = {
            "company_id":              company_id,
            "source_type":             source_type,
            "source_title":            title,
            "source_url":              doc_url,
            "source_date":             filing_date,
            "filing_type":             form_type,
            "published_date":          filing_date,
            "source_reliability_score": reliability,
            "summary":                 text,          # full text, up to MAX_TEXT_CHARS
        }

        with get_cursor(conn) as cur:
            cur.execute(INSERT_SQL, params)
            row = cur.fetchone()
            if row:
                eid = row["evidence_id"]
                evidence_ids.append(eid)
                print(f"  [edgar] saved evidence_id={eid} ({source_type}, {len(text):,} chars) for {ticker}")
            conn.commit()

        collected[form_type] = collected.get(form_type, 0) + 1

    return evidence_ids
