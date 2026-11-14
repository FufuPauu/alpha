"""Compare saved equity analyses without averaging currencies or model families."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from dashboard.workspace import render_downloads


def render_comparison():
    st.title("Comparador de análisis")
    st.caption("Compara supuestos, cobertura y valoración relativa de los análisis terminados durante esta sesión.")
    entries = [v for v in st.session_state.get("analysis_history",[]) if v["kind"]=="Acciones"]
    if not entries:
        st.info("Completa un análisis de acciones para añadirlo al comparador. Puedes comparar varias empresas o distintas hipótesis de la misma empresa.")
        return
    selected = st.multiselect("Análisis a comparar",range(len(entries)),default=list(range(min(4,len(entries)))),max_selections=4,
                              format_func=lambda n:f"{entries[n]['name']} · {entries[n]['time']} · {entries[n]['id']}")
    rows = []
    for index in selected:
        entry = entries[index]
        r = entry["analysis"]
        m = r["snapshot"]["assumptions"]
        rows.append(dict(Análisis=entry["name"]+" · "+entry["id"][:6],Divisa=r["currency"],Precio=r["price"],Valor=r["final"].get("target_price"),
                         Upside=r["final"].get("upside"),Cobertura=r["final"].get("valuation_coverage"),
                         WACC=r["layers"]["3"]["metrics"].get("wacc"),ERP=m["erp"],**{"g terminal":m["g_terminal"],"Fecha datos":r["observed_at"]}))
    if rows:
        frame = pd.DataFrame(rows)
        st.dataframe(frame,hide_index=True,width="stretch",column_config={k:st.column_config.NumberColumn(format="percent") for k in ("Upside","Cobertura","WACC","ERP","g terminal")})
        fig = go.Figure(go.Bar(x=frame.Análisis,y=frame.Upside*100,marker_color="#147D73"))
        fig.update_layout(template="plotly_white",height=300,yaxis_title="Valor / precio − 1 (%)",margin=dict(l=20,r=20,t=20,b=20))
        st.plotly_chart(fig,width="stretch")
        st.caption("Comparación de valor relativo bajo supuestos. Los precios en distintas monedas se mantienen separados y no se suman.")
        for index in selected:
            r = entries[index]["analysis"]
            with st.expander(entries[index]["name"]+" · informes · "+entries[index]["id"]):
                render_downloads(r,"Acciones",key_prefix=entries[index]["id"])
