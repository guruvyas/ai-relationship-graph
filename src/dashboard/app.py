"""Streamlit dashboard for the AI Relationship Graph."""
import os
import sys
import tempfile

import streamlit as st
import pandas as pd
import streamlit.components.v1 as components

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_conn, get_cursor
from src.graph.graph_builder import build_graph, get_graph_stats, export_pyvis_html

st.set_page_config(
    page_title="AI Relationship Graph",
    page_icon="🤖",
    layout="wide",
)

SENTIMENT_EMOJI = {
    "positive":  "🟢",
    "praise":    "🌟",
    "neutral":   "⚪",
    "warning":   "🟡",
    "negative":  "🔴",
    "threat":    "🚨",
}
IMPACT_EMOJI = {
    "tariff":           "💰",
    "deal":             "🤝",
    "praise":           "👍",
    "ban":              "🚫",
    "investigation":    "🔍",
    "contract":         "📄",
    "criticism":        "👎",
    "executive_order":  "📜",
    "investment":       "📈",
    "sanction":         "⛔",
    "trade_war":        "⚔️",
    "policy":           "🏛️",
    "other":            "📌",
}

# ── DB helpers ────────────────────────────────────────────────────────────────

@st.cache_resource(show_spinner=False)
def _db_conn():
    return get_conn()


@st.cache_data(ttl=60, show_spinner=False)
def load_companies():
    conn = _db_conn()
    sql = """
    SELECT
        c.ticker,
        c.company_name,
        c.ai_layer,
        c.sector,
        c.exchange,
        c.active_flag,
        COUNT(ar.relationship_id) AS confirmed_relationships
    FROM companies c
    LEFT JOIN approved_relationships ar
        ON (ar.source_company_id = c.company_id OR ar.target_company_id = c.company_id)
        AND ar.relationship_status = 'active_confirmed'
    GROUP BY c.company_id, c.ticker, c.company_name, c.ai_layer, c.sector, c.exchange, c.active_flag
    ORDER BY c.ticker;
    """
    with get_cursor(conn) as cur:
        cur.execute(sql)
        return pd.DataFrame([dict(r) for r in cur.fetchall()])


@st.cache_data(ttl=60, show_spinner=False)
def load_relationships():
    conn = _db_conn()
    sql = """
    SELECT
        ar.relationship_id,
        sc.ticker  AS source_ticker,
        sc.company_name AS source_company,
        COALESCE(tc.ticker, 'N/A') AS target_ticker,
        COALESCE(tc.company_name, 'External / Unknown') AS target_company,
        ar.relationship_type,
        ar.ai_theme,
        ar.direct_or_indirect,
        ar.confidence_score,
        ar.relationship_status,
        ar.last_verified_date
    FROM approved_relationships ar
    JOIN companies sc ON sc.company_id = ar.source_company_id
    LEFT JOIN companies tc ON tc.company_id = ar.target_company_id
    ORDER BY ar.confidence_score DESC NULLS LAST;
    """
    with get_cursor(conn) as cur:
        cur.execute(sql)
        return pd.DataFrame([dict(r) for r in cur.fetchall()])


@st.cache_data(ttl=60, show_spinner=False)
def load_evidence():
    conn = _db_conn()
    sql = """
    SELECT
        es.evidence_id,
        c.ticker,
        c.company_name,
        es.source_type,
        es.source_title,
        es.source_date,
        es.source_url,
        es.source_reliability_score,
        es.retrieved_date
    FROM evidence_sources es
    JOIN companies c ON c.company_id = es.company_id
    ORDER BY es.source_date DESC NULLS LAST;
    """
    with get_cursor(conn) as cur:
        cur.execute(sql)
        return pd.DataFrame([dict(r) for r in cur.fetchall()])


@st.cache_data(ttl=120, show_spinner=False)
def load_trump_mentions():
    conn = _db_conn()
    sql = """
    SELECT
        tm.mention_id,
        tm.statement_date,
        tm.company_name_raw,
        COALESCE(tm.ticker_mentioned, c.ticker) AS ticker,
        tm.sentiment,
        tm.impact_type,
        tm.ai_related,
        tm.headline,
        tm.key_quote,
        tm.impact_summary,
        es.source_url
    FROM trump_mentions tm
    LEFT JOIN companies c ON c.company_id = tm.company_id
    LEFT JOIN evidence_sources es ON es.evidence_id = tm.evidence_id
    ORDER BY tm.statement_date DESC NULLS LAST, tm.mention_id DESC;
    """
    with get_cursor(conn) as cur:
        cur.execute(sql)
        return pd.DataFrame([dict(r) for r in cur.fetchall()])


@st.cache_data(ttl=120, show_spinner=False)
def build_graph_html() -> tuple[str, dict]:
    """Build the pyvis HTML string and graph stats. Cached for 2 minutes."""
    conn = _db_conn()
    G = build_graph(conn)
    stats = get_graph_stats(G)

    with tempfile.NamedTemporaryFile(suffix=".html", delete=False) as tmp:
        tmp_path = tmp.name

    export_pyvis_html(G, tmp_path)
    with open(tmp_path, "r", encoding="utf-8") as f:
        html = f.read()
    os.unlink(tmp_path)
    return html, stats


# ── layout ────────────────────────────────────────────────────────────────────

st.title("AI Relationship Graph")
st.caption("End-to-end pipeline: SEC EDGAR → Claude extraction → relationship graph")

tab_companies, tab_relationships, tab_graph, tab_evidence, tab_trump = st.tabs(
    ["Companies", "Relationships", "Graph", "Evidence", "🇺🇸 Trump Watch"]
)

# ── Tab 1: Companies ──────────────────────────────────────────────────────────
with tab_companies:
    st.subheader("Core Universe")
    try:
        df_companies = load_companies()
        if df_companies.empty:
            st.info("No companies found. Run `make seed` to populate the universe.")
        else:
            # Summary metrics
            col1, col2, col3 = st.columns(3)
            col1.metric("Companies", len(df_companies))
            col2.metric("Active", int(df_companies["active_flag"].sum()))
            col3.metric(
                "Total Confirmed Relationships",
                int(df_companies["confirmed_relationships"].sum()),
            )

            st.dataframe(
                df_companies[
                    ["ticker", "company_name", "ai_layer", "sector", "exchange",
                     "active_flag", "confirmed_relationships"]
                ],
                use_container_width=True,
                hide_index=True,
            )
    except Exception as exc:
        st.error(f"Database error: {exc}")
        st.info("Make sure the Docker stack is running: `make up`")

# ── Tab 2: Relationships ──────────────────────────────────────────────────────
with tab_relationships:
    st.subheader("Approved Relationships")
    try:
        df_rel = load_relationships()
        if df_rel.empty:
            st.info("No approved relationships yet. Run the pipeline: `make pipeline`")
        else:
            col1, col2, col3 = st.columns(3)

            # Filter: status
            statuses = ["All"] + sorted(df_rel["relationship_status"].dropna().unique().tolist())
            sel_status = col1.selectbox("Status", statuses)

            # Filter: confidence range
            min_conf = int(df_rel["confidence_score"].min() or 0)
            max_conf = int(df_rel["confidence_score"].max() or 100)
            conf_range = col2.slider(
                "Confidence score range",
                min_value=0, max_value=100,
                value=(min_conf, max_conf),
            )

            # Filter: relationship_type
            rel_types = ["All"] + sorted(df_rel["relationship_type"].dropna().unique().tolist())
            sel_type = col3.selectbox("Relationship type", rel_types)

            mask = (
                df_rel["confidence_score"].fillna(0).between(conf_range[0], conf_range[1])
            )
            if sel_status != "All":
                mask &= df_rel["relationship_status"] == sel_status
            if sel_type != "All":
                mask &= df_rel["relationship_type"] == sel_type

            filtered = df_rel[mask]
            st.caption(f"Showing {len(filtered)} of {len(df_rel)} relationships")
            st.dataframe(
                filtered[
                    ["source_ticker", "source_company", "target_ticker", "target_company",
                     "relationship_type", "ai_theme", "confidence_score",
                     "relationship_status", "last_verified_date"]
                ],
                use_container_width=True,
                hide_index=True,
            )
    except Exception as exc:
        st.error(f"Database error: {exc}")

# ── Tab 3: Graph ──────────────────────────────────────────────────────────────
with tab_graph:
    st.subheader("Interactive Relationship Graph")
    if st.button("Refresh graph"):
        build_graph_html.clear()
        st.rerun()

    try:
        with st.spinner("Building graph …"):
            html, stats = build_graph_html()

        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Nodes", stats["node_count"])
        col2.metric("Edges", stats["edge_count"])
        col3.metric("Density", stats["density"])
        col4.metric("Top hub", stats["most_connected_nodes"][0]["label"]
                    if stats["most_connected_nodes"] else "N/A")

        st.markdown("**Most connected companies**")
        if stats["most_connected_nodes"]:
            hub_df = pd.DataFrame(stats["most_connected_nodes"])[["label", "degree"]]
            hub_df.columns = ["Company", "Degree"]
            st.dataframe(hub_df, use_container_width=False, hide_index=True)

        if html:
            components.html(html, height=650, scrolling=False)
        else:
            st.info("No graph data. Run the pipeline to generate relationships.")

    except Exception as exc:
        st.error(f"Graph error: {exc}")

# ── Tab 4: Evidence ───────────────────────────────────────────────────────────
with tab_evidence:
    st.subheader("Evidence Sources")
    try:
        df_ev = load_evidence()
        if df_ev.empty:
            st.info("No evidence collected yet. Run the pipeline: `make pipeline`")
        else:
            # Filter by company
            companies_list = ["All"] + sorted(df_ev["ticker"].dropna().unique().tolist())
            sel_company = st.selectbox("Filter by company", companies_list)

            if sel_company != "All":
                df_ev = df_ev[df_ev["ticker"] == sel_company]

            st.caption(f"Showing {len(df_ev)} evidence records")
            st.dataframe(
                df_ev[
                    ["ticker", "company_name", "source_type", "source_title",
                     "source_date", "source_reliability_score", "retrieved_date"]
                ],
                use_container_width=True,
                hide_index=True,
            )

            # Show source URLs in an expander
            with st.expander("Source URLs"):
                for _, row in df_ev.iterrows():
                    if row.get("source_url"):
                        st.markdown(f"- [{row['source_title']}]({row['source_url']})")
    except Exception as exc:
        st.error(f"Database error: {exc}")

# ── Tab 5: Trump Watch ────────────────────────────────────────────────────────
with tab_trump:
    st.subheader("🇺🇸 Trump Watch — Daily Company Intelligence")
    st.caption("Tracks every public company Trump mentions in news, statements, and policies. Updated each pipeline run.")

    if st.button("🔄 Refresh Trump data"):
        load_trump_mentions.clear()
        st.rerun()

    try:
        df_trump = load_trump_mentions()

        if df_trump.empty:
            st.info("No Trump mentions yet. Run the pipeline to collect data: `make pipeline`")
        else:
            # ── Summary metrics ───────────────────────────────────────────────
            col1, col2, col3, col4 = st.columns(4)
            col1.metric("Total Mentions",    len(df_trump))
            col2.metric("Companies Tracked", df_trump["company_name_raw"].nunique())
            col3.metric("Negative / Threat",
                        int((df_trump["sentiment"].isin(["negative","threat","warning"])).sum()))
            col4.metric("AI Related",
                        int(df_trump["ai_related"].fillna(False).sum()))

            st.divider()

            # ── Filters ───────────────────────────────────────────────────────
            col1, col2, col3 = st.columns(3)
            sentiments = ["All"] + sorted(df_trump["sentiment"].dropna().unique().tolist())
            impacts    = ["All"] + sorted(df_trump["impact_type"].dropna().unique().tolist())
            companies  = ["All"] + sorted(df_trump["company_name_raw"].dropna().unique().tolist())

            sel_sentiment = col1.selectbox("Sentiment", sentiments)
            sel_impact    = col2.selectbox("Impact type", impacts)
            sel_company   = col3.selectbox("Company", companies)

            mask = pd.Series([True] * len(df_trump))
            if sel_sentiment != "All": mask &= df_trump["sentiment"]    == sel_sentiment
            if sel_impact    != "All": mask &= df_trump["impact_type"]  == sel_impact
            if sel_company   != "All": mask &= df_trump["company_name_raw"] == sel_company
            df_filtered = df_trump[mask].copy()

            # ── Charts ────────────────────────────────────────────────────────
            col_left, col_right = st.columns(2)

            with col_left:
                st.markdown("**Most mentioned companies**")
                top_companies = (
                    df_filtered["company_name_raw"]
                    .value_counts()
                    .head(15)
                    .reset_index()
                )
                top_companies.columns = ["Company", "Mentions"]
                st.bar_chart(top_companies.set_index("Company"))

            with col_right:
                st.markdown("**Sentiment breakdown**")
                sentiment_counts = (
                    df_filtered["sentiment"]
                    .value_counts()
                    .reset_index()
                )
                sentiment_counts.columns = ["Sentiment", "Count"]
                st.bar_chart(sentiment_counts.set_index("Sentiment"))

            st.divider()

            # ── Daily cards ───────────────────────────────────────────────────
            st.markdown(f"**{len(df_filtered)} mentions** — most recent first")

            for _, row in df_filtered.head(100).iterrows():
                sent_emoji   = SENTIMENT_EMOJI.get(row.get("sentiment", "neutral"), "⚪")
                impact_emoji = IMPACT_EMOJI.get(row.get("impact_type",  "other"),   "📌")
                date_str     = str(row.get("statement_date") or "Unknown date")
                company      = row.get("company_name_raw", "Unknown")
                ticker       = f" ({row['ticker']})" if row.get("ticker") else ""
                headline     = row.get("headline") or ""
                quote        = row.get("key_quote") or ""
                summary      = row.get("impact_summary") or ""
                url          = row.get("source_url") or ""

                with st.container(border=True):
                    h_col, d_col = st.columns([4, 1])
                    h_col.markdown(
                        f"{sent_emoji} **{company}{ticker}** &nbsp;|&nbsp; "
                        f"{impact_emoji} `{row.get('impact_type','other').upper()}`"
                        + (" &nbsp;🤖" if row.get("ai_related") else "")
                    )
                    d_col.caption(date_str)

                    if headline:
                        st.markdown(f"📰 *{headline[:120]}*")
                    if quote:
                        st.markdown(f"> {quote}")
                    if summary:
                        st.markdown(summary)
                    if url:
                        st.markdown(f"[Read article →]({url})")

    except Exception as exc:
        st.error(f"Error loading Trump data: {exc}")
