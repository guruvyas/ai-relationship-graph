"""
Extract company mentions, sentiment, and impact type from Trump-related news
using DeepSeek. Saves results to the trump_mentions table.
"""
import json, os, sys
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from src.db.connection import get_cursor

MODEL = "deepseek-chat"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"

VALID_SENTIMENTS = {"positive", "negative", "neutral", "threat", "warning", "praise"}
VALID_IMPACTS    = {
    "tariff", "deal", "praise", "ban", "investigation",
    "contract", "criticism", "executive_order", "investment",
    "sanction", "trade_war", "policy", "other"
}

SYSTEM_PROMPT = """You are a financial intelligence analyst specializing in political risk.
Extract all public company mentions from Trump-related news headlines and descriptions.
Always respond with valid JSON only. No markdown, no explanation."""

EXTRACT_PROMPT = """Analyze this Trump-related news article and extract every PUBLIC COMPANY mentioned.

For each company found, return a JSON array with objects:
- company_name: exact company name as mentioned
- ticker: stock ticker if you know it (e.g. NVDA, MSFT), or null
- sentiment: one of [positive, negative, neutral, threat, warning, praise]
- impact_type: one of [tariff, deal, praise, ban, investigation, contract, criticism, executive_order, investment, sanction, trade_war, policy, other]
- ai_related: true if the mention is related to AI, chips, cloud, or data centers
- key_quote: the exact phrase from the text mentioning this company (max 200 chars)
- impact_summary: one sentence describing what Trump said or did regarding this company

Return ONLY a valid JSON array. If no public companies are mentioned, return [].

Article:
{text}"""


def _get_client() -> OpenAI:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY not set in .env")
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def extract_trump_mentions(evidence_id: int, text: str, pub_date) -> list[dict]:
    """Call DeepSeek to extract company mentions from a Trump news article."""
    if not text.strip():
        return []
    try:
        client = _get_client()
    except RuntimeError as e:
        print(f"  [trump_extractor] {e}")
        return []

    try:
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user",   "content": EXTRACT_PROMPT.format(text=text[:3000])},
            ],
            max_tokens=2048,
            temperature=0.0,
        )
    except Exception as exc:
        print(f"  [trump_extractor] API error for evidence_id={evidence_id}: {exc}")
        return []

    raw = resp.choices[0].message.content.strip()
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

    try:
        mentions = json.loads(raw)
    except json.JSONDecodeError:
        return []

    if not isinstance(mentions, list):
        return []

    for m in mentions:
        m["evidence_id"] = evidence_id
        m["statement_date"] = pub_date
        # Normalise fields
        m["sentiment"]    = m.get("sentiment", "neutral").lower()
        m["impact_type"]  = m.get("impact_type", "other").lower()
        if m["sentiment"]    not in VALID_SENTIMENTS: m["sentiment"]    = "neutral"
        if m["impact_type"]  not in VALID_IMPACTS:    m["impact_type"]  = "other"

    return mentions


def _resolve_company_id(company_name: str, ticker: str | None, conn) -> int | None:
    """Try to match a mentioned company to one in our companies table."""
    with get_cursor(conn) as cur:
        if ticker:
            cur.execute(
                "SELECT company_id FROM companies WHERE UPPER(ticker) = UPPER(%s)", (ticker,)
            )
            row = cur.fetchone()
            if row:
                return row["company_id"]
        # Fuzzy name match
        cur.execute(
            "SELECT company_id FROM companies WHERE LOWER(company_name) LIKE LOWER(%s)",
            (f"%{company_name[:20]}%",)
        )
        row = cur.fetchone()
        return row["company_id"] if row else None


def save_trump_mentions(mentions: list[dict], conn) -> int:
    INSERT_SQL = """
    INSERT INTO trump_mentions (
        evidence_id, company_id, company_name_raw, ticker_mentioned,
        sentiment, impact_type, ai_related, statement_date,
        headline, key_quote, impact_summary
    ) VALUES (
        %(evidence_id)s, %(company_id)s, %(company_name_raw)s, %(ticker_mentioned)s,
        %(sentiment)s, %(impact_type)s, %(ai_related)s, %(statement_date)s,
        %(headline)s, %(key_quote)s, %(impact_summary)s
    )
    RETURNING mention_id;
    """
    inserted = 0
    with get_cursor(conn) as cur:
        for m in mentions:
            company_id = _resolve_company_id(
                m.get("company_name", ""), m.get("ticker"), conn
            )
            params = {
                "evidence_id":       m.get("evidence_id"),
                "company_id":        company_id,
                "company_name_raw":  m.get("company_name", "")[:200],
                "ticker_mentioned":  (m.get("ticker") or "")[:20] or None,
                "sentiment":         m.get("sentiment", "neutral"),
                "impact_type":       m.get("impact_type", "other"),
                "ai_related":        bool(m.get("ai_related", False)),
                "statement_date":    m.get("statement_date"),
                "headline":          m.get("headline", "")[:500] or None,
                "key_quote":         (m.get("key_quote") or "")[:500] or None,
                "impact_summary":    (m.get("impact_summary") or "")[:1000] or None,
            }
            try:
                cur.execute(INSERT_SQL, params)
                if cur.fetchone():
                    inserted += 1
            except Exception as exc:
                conn.rollback()
                print(f"  [trump_extractor] insert error: {exc}")
                continue
        conn.commit()
    return inserted


def run_trump_extraction(evidence_ids: list[int], conn) -> int:
    """Extract and save Trump mentions for a list of evidence_ids."""
    total = 0
    for eid in evidence_ids:
        with get_cursor(conn) as cur:
            cur.execute(
                "SELECT evidence_id, summary, source_date, source_title FROM evidence_sources WHERE evidence_id = %s",
                (eid,)
            )
            row = cur.fetchone()
        if not row or not row["summary"]:
            continue

        mentions = extract_trump_mentions(eid, row["summary"], row["source_date"])
        # Attach headline to each mention
        for m in mentions:
            m["headline"] = row["source_title"]

        if mentions:
            saved = save_trump_mentions(mentions, conn)
            total += saved
            print(f"  [trump_extractor] evidence_id={eid}: {saved} company mentions saved")

    return total
