"""Streamlit dashboard for Finding Alphas."""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    st.set_page_config(page_title="Finding Alphas", layout="wide", page_icon="FA")
    from dashboard.workspace import apply_style, render_history
    apply_style()
    st.sidebar.title("Finding Alphas")
    st.sidebar.caption("Investigación y valoración")
    # Restore history before constructing the navigation widget.
    render_history()
    module = st.sidebar.radio("Espacio de trabajo", ["Mercados", "Acciones", "Warrants", "Comparador", "Otros instrumentos", "Backtesting", "Funciones y límites"],index=1,key="workspace_section")
    st.sidebar.divider()
    st.sidebar.caption("Fuentes gratuitas con fecha visible. Datos observados y supuestos se revisan dentro de cada análisis.")

    if module=="Mercados":
        from dashboard.markets_page import render_markets
        render_markets()
        return
    if module=="Comparador":
        from dashboard.comparison_page import render_comparison
        render_comparison()
        return

    if module == "Acciones":
        from dashboard.equity_page import render_company
        render_company()
        return
    if module == "Warrants":
        from dashboard.warrants_page import render_warrants
        render_warrants()
        return

    if module == "Otros instrumentos":
        from dashboard.financial_lab import render_lab
        render_lab()
        return

    if module == "Backtesting":
        from dashboard.research_page import render_research

        render_research()
        return

    from dashboard.workspace import render_capabilities
    render_capabilities()


if __name__ == "__main__":
    main()
