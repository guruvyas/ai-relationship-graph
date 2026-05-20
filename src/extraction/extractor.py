"""LLM-based relationship extraction using DeepSeek API (OpenAI-compatible)."""
import json
import os
import sys

from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

VALID_RELATIONSHIP_TYPES = {
    "Customer", "Supplier", "Strategic partner", "Technology partner",
    "Cloud provider", "Chip supplier", "Server provider",
    "Data center operator", "Power provider", "Cooling provider",
    "Construction contractor", "Joint venture", "Licensing partner",
    "Investor", "Acquisition target", "Government contract",
    "Unnamed hyperscaler", "Unnamed AI cloud provider",
}

VALID_AI_THEMES = {
    "AI accelerators", "GPUs", "Custom AI silicon", "AI networking",
    "AI servers", "Rack-scale AI systems", "AI cloud infrastructure",
    "Hyperscale data centers", "Liquid cooling", "Thermal management",
    "Power management", "Electrical infrastructure", "Grid infrastructure",
    "Nuclear power for data centers", "Renewable energy for data centers",
    "Data center construction", "AI storage infrastructure",
}

MODEL = "deepseek-chat"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"


def _get_client() -> OpenAI:
    api_key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not api_key or api_key == "your_key_here":
        raise RuntimeError("DEEPSEEK_API_KEY is not set in .env")
    return OpenAI(api_key=api_key, base_url=DEEPSEEK_BASE_URL)


def _build_prompt(source_company: str, text: str) -> str:
    return f"""You are an AI financial intelligence analyst. Analyze the following SEC filing excerpt from {source_company}.

Extract ALL named companies, suppliers, customers, partners, infrastructure providers, data center operators, power providers, chip suppliers, cloud providers, or server providers mentioned that have an AI-related business relationship with {source_company}.

For each relationship found, output a JSON array with objects having these exact fields:
- target_company_name: exact company name as mentioned in the text
- relationship_type: one of [{", ".join(sorted(VALID_RELATIONSHIP_TYPES))}]
- ai_theme: one of [{", ".join(sorted(VALID_AI_THEMES))}]
- direct_or_indirect: "direct" or "indirect"
- evidence_quote: exact quote from the text supporting this relationship (max 300 chars)
- confidence_score: integer 0-100 based on clarity and strength of evidence
- reasoning: one sentence explaining why this is an AI-related relationship

Return ONLY a valid JSON array. No markdown, no explanation outside the JSON. If no AI-related relationships are found, return [].

SEC Filing Excerpt:
{text}"""


def extract_relationships(
    evidence_text: str,
    source_company: str,
    evidence_id: int,
) -> list[dict]:
    """Call DeepSeek to extract AI-related relationships from evidence_text."""
    if not evidence_text.strip():
        print(f"  [extractor] evidence_id={evidence_id} is empty — skipping")
        return []

    try:
        client = _get_client()
    except RuntimeError as exc:
        print(f"  [extractor] ERROR: {exc}")
        return []

    prompt = _build_prompt(source_company, evidence_text)

    try:
        print(f"  [extractor] calling DeepSeek for evidence_id={evidence_id}, company={source_company} …")
        response = client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": "You are a financial intelligence analyst. Always respond with valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=4096,
            temperature=0.0,
        )
    except Exception as exc:
        print(f"  [extractor] DeepSeek API error for evidence_id={evidence_id}: {exc}")
        return []

    raw = response.choices[0].message.content.strip()
    # Strip markdown code fences if model adds them
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()

    try:
        candidates = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"  [extractor] JSON parse error for evidence_id={evidence_id}: {exc}")
        print(f"  [extractor] raw response (first 500 chars): {raw[:500]}")
        return []

    if not isinstance(candidates, list):
        print(f"  [extractor] unexpected response type: {type(candidates)}")
        return []

    for c in candidates:
        c["evidence_id"] = evidence_id

    print(f"  [extractor] found {len(candidates)} candidates for evidence_id={evidence_id}")
    return candidates


def save_candidates(candidates: list[dict], source_company_id: int, conn) -> int:
    """Insert extracted candidates into relationship_candidates. Returns count inserted."""
    if not candidates:
        return 0

    INSERT_SQL = """
    INSERT INTO relationship_candidates (
        source_company_id, target_company_name, relationship_type,
        ai_theme, direct_or_indirect, evidence_id, evidence_quote,
        candidate_confidence_score, candidate_status, review_notes
    ) VALUES (
        %(source_company_id)s, %(target_company_name)s, %(relationship_type)s,
        %(ai_theme)s, %(direct_or_indirect)s, %(evidence_id)s, %(evidence_quote)s,
        %(candidate_confidence_score)s, 'candidate', %(review_notes)s
    )
    RETURNING candidate_id;
    """

    inserted = 0
    with get_cursor(conn) as cur:
        for c in candidates:
            params = {
                "source_company_id": source_company_id,
                "target_company_name": c.get("target_company_name", ""),
                "relationship_type": c.get("relationship_type", ""),
                "ai_theme": c.get("ai_theme", ""),
                "direct_or_indirect": c.get("direct_or_indirect", "direct"),
                "evidence_id": c.get("evidence_id"),
                "evidence_quote": (c.get("evidence_quote") or "")[:1000],
                "candidate_confidence_score": int(c.get("confidence_score", 0)),
                "review_notes": c.get("reasoning", ""),
            }
            try:
                cur.execute(INSERT_SQL, params)
                if cur.fetchone():
                    inserted += 1
            except Exception as exc:
                print(f"  [extractor] WARNING: could not insert candidate: {exc}")
                conn.rollback()
                continue
        conn.commit()

    print(f"  [extractor] inserted {inserted} candidates for company_id={source_company_id}")
    return inserted


def extract_and_save_for_company(
    company_id: int,
    ticker: str,
    company_name: str,
    evidence_ids: list[int],
    conn,
) -> int:
    """Run extraction for all evidence_ids of a company. Returns total candidates saved."""
    if not evidence_ids:
        return 0

    total = 0
    for eid in evidence_ids:
        with get_cursor(conn) as cur:
            cur.execute("SELECT evidence_id, summary FROM evidence_sources WHERE evidence_id = %s", (eid,))
            row = cur.fetchone()

        if not row or not row["summary"]:
            continue

        candidates = extract_relationships(
            evidence_text=row["summary"],
            source_company=company_name,
            evidence_id=eid,
        )
        total += save_candidates(candidates, company_id, conn)

    return total
