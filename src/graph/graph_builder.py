"""Build a NetworkX graph from approved relationships and export to pyvis HTML."""
import os
import sys

import networkx as nx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from src.db.connection import get_cursor

# ── sector colour palette ─────────────────────────────────────────────────────
SECTOR_COLOURS = {
    "Technology": "#4A90E2",      # blue
    "Energy": "#2ECC71",          # green
    "Industrials": "#F39C12",     # orange
    "Utilities": "#9B59B6",       # purple
    "Healthcare": "#E74C3C",      # red
    "Financials": "#1ABC9C",      # teal
    "Consumer": "#F1C40F",        # yellow
    "Real Estate": "#E67E22",     # dark orange
}
DEFAULT_COLOUR = "#95A5A6"        # grey for unknown


def _edge_colour(confidence: int) -> str:
    if confidence is None:
        return DEFAULT_COLOUR
    if confidence >= 75:
        return "#2ECC71"   # green
    if confidence >= 50:
        return "#F39C12"   # yellow
    return "#E74C3C"       # red


# ── public API ────────────────────────────────────────────────────────────────

def build_graph(conn) -> nx.DiGraph:
    """
    Build and return a directed NetworkX graph from approved_relationships.

    Node attributes: ticker, ai_layer, sector
    Edge attributes: relationship_type, ai_theme, confidence_score, relationship_status
    """
    NODES_SQL = """
    SELECT DISTINCT company_id, ticker, company_name, ai_layer, sector
    FROM companies
    WHERE active_flag = true;
    """

    EDGES_SQL = """
    SELECT
        ar.relationship_id,
        ar.source_company_id,
        ar.target_company_id,
        sc.ticker       AS source_ticker,
        sc.company_name AS source_name,
        tc.ticker       AS target_ticker,
        tc.company_name AS target_name,
        rc.target_company_name AS candidate_target_name,
        ar.relationship_type,
        ar.ai_theme,
        ar.confidence_score,
        ar.relationship_status
    FROM approved_relationships ar
    JOIN companies sc ON sc.company_id = ar.source_company_id
    LEFT JOIN companies tc ON tc.company_id = ar.target_company_id
    LEFT JOIN relationship_candidates rc
        ON rc.evidence_id = ar.evidence_id
        AND rc.source_company_id = ar.source_company_id
        AND rc.candidate_status = 'approved'
    WHERE ar.relationship_status IN ('active_confirmed', 'active_unconfirmed');
    """

    G = nx.DiGraph()

    with get_cursor(conn) as cur:
        # Add all known core companies as nodes
        cur.execute(NODES_SQL)
        for row in cur.fetchall():
            G.add_node(
                row["company_id"],
                label=row["ticker"] or row["company_name"],
                ticker=row["ticker"],
                name=row["company_name"],
                ai_layer=row["ai_layer"] or "",
                sector=row["sector"] or "Unknown",
                node_type="core",
            )

        # Add edges — including discovered external company nodes
        cur.execute(EDGES_SQL)
        seen_edges = set()
        for row in cur.fetchall():
            source_id = row["source_company_id"]

            # Resolve target: use known company_id or create a synthetic string node
            target_id = row["target_company_id"]
            target_label = (
                row["target_ticker"] or row["target_name"]
                or row["candidate_target_name"] or "Unknown"
            )

            if target_id is None:
                # External company not yet in our universe — use name as node key
                target_node_key = f"ext::{target_label}"
                if target_node_key not in G.nodes:
                    G.add_node(
                        target_node_key,
                        label=target_label,
                        ticker="",
                        name=target_label,
                        ai_layer="",
                        sector="External",
                        node_type="discovered",
                    )
                edge_target = target_node_key
            else:
                if target_id not in G.nodes:
                    G.add_node(
                        target_id,
                        label=target_label,
                        ticker=row["target_ticker"] or "",
                        name=row["target_name"] or "",
                        ai_layer="",
                        sector="Unknown",
                        node_type="core",
                    )
                edge_target = target_id

            edge_key = (source_id, edge_target, row["relationship_type"])
            if edge_key in seen_edges:
                continue
            seen_edges.add(edge_key)

            G.add_edge(
                source_id,
                edge_target,
                relationship_type=row["relationship_type"],
                ai_theme=row["ai_theme"] or "",
                confidence_score=row["confidence_score"] or 0,
                relationship_status=row["relationship_status"],
            )

    return G


def get_graph_stats(G: nx.DiGraph) -> dict:
    """Return basic statistics about the graph."""
    degree_map = dict(G.degree())
    top5 = sorted(degree_map.items(), key=lambda x: x[1], reverse=True)[:5]
    top5_labels = [
        {"node_id": nid, "label": G.nodes[nid].get("label", str(nid)), "degree": deg}
        for nid, deg in top5
    ]

    return {
        "node_count": G.number_of_nodes(),
        "edge_count": G.number_of_edges(),
        "most_connected_nodes": top5_labels,
        "density": round(nx.density(G), 4),
    }


def export_pyvis_html(G: nx.DiGraph, output_path: str) -> None:
    """
    Export the graph to an interactive pyvis HTML file.

    Node colour  → by sector
    Node size    → proportional to degree (min 15, max 50)
    Edge colour  → confidence score (green/yellow/red)
    """
    try:
        from pyvis.network import Network
    except ImportError:
        print("  [graph] WARNING: pyvis not installed — skipping HTML export")
        return

    net = Network(
        height="600px",
        width="100%",
        directed=True,
        notebook=False,
        bgcolor="#1a1a2e",
        font_color="white",
    )

    # Compute degree for sizing
    degree_map = dict(G.degree())
    max_degree = max(degree_map.values(), default=1)

    for node_id, attrs in G.nodes(data=True):
        degree = degree_map.get(node_id, 0)
        size = 15 + int((degree / max(max_degree, 1)) * 35)
        sector = attrs.get("sector", "Unknown")
        node_type = attrs.get("node_type", "core")
        colour = "#E8A838" if node_type == "discovered" else SECTOR_COLOURS.get(sector, DEFAULT_COLOUR)
        label = attrs.get("label", str(node_id))
        title = (
            f"<b>{attrs.get('name', label)}</b><br>"
            f"Ticker: {attrs.get('ticker', 'N/A')}<br>"
            f"Layer: {attrs.get('ai_layer', 'N/A')}<br>"
            f"Sector: {sector}<br>"
            f"Degree: {degree}"
        )
        net.add_node(
            node_id,
            label=label,
            title=title,
            color=colour,
            size=size,
        )

    for src, tgt, edata in G.edges(data=True):
        confidence = edata.get("confidence_score", 0)
        colour = _edge_colour(confidence)
        title = (
            f"Type: {edata.get('relationship_type', 'N/A')}<br>"
            f"Theme: {edata.get('ai_theme', 'N/A')}<br>"
            f"Confidence: {confidence}<br>"
            f"Status: {edata.get('relationship_status', 'N/A')}"
        )
        net.add_edge(
            src, tgt,
            title=title,
            color=colour,
            arrows="to",
        )

    # Layout and physics options
    net.set_options("""
    {
      "physics": {
        "barnesHut": {
          "gravitationalConstant": -8000,
          "springLength": 150,
          "springConstant": 0.04
        },
        "stabilization": {"iterations": 200}
      },
      "interaction": {"hover": true, "navigationButtons": true, "keyboard": true}
    }
    """)

    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)
    net.write_html(output_path)
    print(f"  [graph] exported pyvis graph → {output_path}")
