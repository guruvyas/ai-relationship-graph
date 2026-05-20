"""Validate relationship candidates and promote them to approved_relationships."""
import sys
import os
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

# ── approved vocabulary (kept in sync with extractor) ────────────────────────
VALID_RELATIONSHIP_TYPES = {
    "Customer", "Supplier", "Strategic partner", "Technology partner",
    "Cloud provider", "Chip supplier", "Server provider",
    "Data center operator", "Power provider", "Cooling provider",
    "Construction contractor", "Joint venture", "Licensing partner",
    "Investor", "Acquisition target", "Government contract",
    "Unnamed hyperscaler", "Unnamed AI cloud provider",
}

MIN_CONFIDENCE_FOR_PROMOTION = 40


# ── validation rules ──────────────────────────────────────────────────────────

def validate_candidate(candidate: dict) -> tuple[bool, str]:
    """
    Apply all 8 TRD validation rules.
    Returns (is_valid: bool, reason: str).
    """
    # Rule 1 — source_company_id is set
    if not candidate.get("source_company_id"):
        return False, "source_company_id is missing"

    # Rule 2 — target_company_name is not empty
    target = (candidate.get("target_company_name") or "").strip()
    if not target:
        return False, "target_company_name is empty"

    # Rule 3 — relationship_type is in approved list
    rel_type = candidate.get("relationship_type", "")
    if rel_type not in VALID_RELATIONSHIP_TYPES:
        return False, f"relationship_type '{rel_type}' is not in approved list"

    # Rule 4 — ai_theme is set
    if not (candidate.get("ai_theme") or "").strip():
        return False, "ai_theme is not set"

    # Rule 5 — evidence_id is set
    if not candidate.get("evidence_id"):
        return False, "evidence_id is missing"

    # Rule 6 — confidence_score >= 40
    score = candidate.get("candidate_confidence_score") or candidate.get("confidence_score") or 0
    if int(score) < MIN_CONFIDENCE_FOR_PROMOTION:
        return False, f"confidence_score {score} < {MIN_CONFIDENCE_FOR_PROMOTION}"

    # Rule 7 — candidate_status is not 'rejected'
    if candidate.get("candidate_status") == "rejected":
        return False, "candidate_status is 'rejected'"

    # Rule 8 — evidence_quote is not empty
    quote = (candidate.get("evidence_quote") or "").strip()
    if not quote:
        return False, "evidence_quote is empty"

    return True, "ok"


def compute_confidence_score(
    base_source_score: int,
    evidence_age_months: int,
    raw_score: int,
) -> int:
    """
    Apply a freshness factor to the raw LLM confidence score.

    Freshness tiers:
      0–6  months  → 1.00
      6–12 months  → 0.85
     12–24 months  → 0.65
     24+  months   → 0.40
    """
    if evidence_age_months <= 6:
        freshness = 1.00
    elif evidence_age_months <= 12:
        freshness = 0.85
    elif evidence_age_months <= 24:
        freshness = 0.65
    else:
        freshness = 0.40

    return min(100, int(raw_score * freshness))


def _age_months(source_date) -> int:
    """Return the age of an evidence source in calendar months."""
    if source_date is None:
        return 24  # assume stale when unknown

    if isinstance(source_date, str):
        try:
            source_date = datetime.strptime(source_date, "%Y-%m-%d").date()
        except ValueError:
            return 24

    today = date.today()
    delta_days = (today - source_date).days
    return max(0, delta_days // 30)


# ── promotion logic ──────────────────────────────────────────────────────────

def promote_candidates(conn) -> tuple[int, int]:
    """
    Query all 'candidate' status rows, validate, and either:
      - Promote to approved_relationships (status='active_confirmed') + log event
      - Reject (candidate_status='rejected')

    Returns (promoted_count, rejected_count).
    """
    SELECT_SQL = """
    SELECT
        rc.*,
        es.source_date,
        es.source_reliability_score
    FROM relationship_candidates rc
    LEFT JOIN evidence_sources es ON es.evidence_id = rc.evidence_id
    WHERE rc.candidate_status = 'candidate'
    ORDER BY rc.candidate_id;
    """

    INSERT_APPROVED_SQL = """
    INSERT INTO approved_relationships (
        source_company_id, target_company_id, relationship_type,
        ai_theme, direct_or_indirect, evidence_id, evidence_quote,
        last_verified_date, relationship_status, confidence_score, notes
    ) VALUES (
        %(source_company_id)s, %(target_company_id)s, %(relationship_type)s,
        %(ai_theme)s, %(direct_or_indirect)s, %(evidence_id)s, %(evidence_quote)s,
        CURRENT_DATE, 'active_confirmed', %(confidence_score)s, %(notes)s
    )
    RETURNING relationship_id;
    """

    INSERT_EVENT_SQL = """
    INSERT INTO relationship_events (relationship_id, event_type, evidence_id, event_notes)
    VALUES (%s, 'confirmed', %s, %s);
    """

    UPDATE_CANDIDATE_SQL = """
    UPDATE relationship_candidates
    SET candidate_status = %s, updated_at = NOW()
    WHERE candidate_id = %s;
    """

    RESOLVE_TARGET_SQL = """
    SELECT company_id FROM companies WHERE LOWER(company_name) = LOWER(%s)
       OR LOWER(ticker) = LOWER(%s)
    LIMIT 1;
    """

    promoted = 0
    rejected = 0

    with get_cursor(conn) as cur:
        cur.execute(SELECT_SQL)
        candidates = [dict(row) for row in cur.fetchall()]

    print(f"  [validator] found {len(candidates)} candidates to evaluate")

    for c in candidates:
        is_valid, reason = validate_candidate(c)

        if not is_valid:
            print(f"  [validator] REJECT candidate_id={c['candidate_id']}: {reason}")
            with get_cursor(conn) as cur:
                cur.execute(UPDATE_CANDIDATE_SQL, ("rejected", c["candidate_id"]))
                conn.commit()
            rejected += 1
            continue

        # Resolve target_company_id if possible
        target_company_id = c.get("target_company_id")
        if not target_company_id:
            with get_cursor(conn) as cur:
                cur.execute(RESOLVE_TARGET_SQL, (
                    c["target_company_name"],
                    c["target_company_name"],
                ))
                row = cur.fetchone()
                if row:
                    target_company_id = row["company_id"]

        # Re-compute confidence with freshness factor
        age = _age_months(c.get("source_date"))
        raw = c.get("candidate_confidence_score") or 0
        base_score = c.get("source_reliability_score") or 80
        final_score = compute_confidence_score(base_score, age, raw)

        params = {
            "source_company_id": c["source_company_id"],
            "target_company_id": target_company_id,
            "relationship_type": c["relationship_type"],
            "ai_theme": c["ai_theme"],
            "direct_or_indirect": c.get("direct_or_indirect", "direct"),
            "evidence_id": c["evidence_id"],
            "evidence_quote": c.get("evidence_quote", ""),
            "confidence_score": final_score,
            "notes": c.get("review_notes", ""),
        }

        try:
            with get_cursor(conn) as cur:
                cur.execute(INSERT_APPROVED_SQL, params)
                rel_row = cur.fetchone()
                rel_id = rel_row["relationship_id"]

                cur.execute(INSERT_EVENT_SQL, (
                    rel_id,
                    c["evidence_id"],
                    f"Auto-promoted from candidate_id={c['candidate_id']}",
                ))

                cur.execute(UPDATE_CANDIDATE_SQL, ("approved", c["candidate_id"]))
                conn.commit()

            print(f"  [validator] PROMOTE candidate_id={c['candidate_id']} "
                  f"→ relationship_id={rel_id} (score={final_score})")
            promoted += 1

        except Exception as exc:
            print(f"  [validator] ERROR promoting candidate_id={c['candidate_id']}: {exc}")
            conn.rollback()
            rejected += 1

    return promoted, rejected
