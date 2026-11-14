"""Contract, observed inputs, risk and reports for a single warrant analysis."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from data.fetcher import DataFetcher
from data.warrant_service import analyze_warrant
from dashboard.workspace import remember_analysis, render_downloads
from financial_core.warrants import WarrantContract


def render_warrants():
    st.title("Análisis de warrants")
    st.caption("Warrants vanilla bancarios. Contrato, paridad, precio, riesgo e informe en una sola vista.")
    a, b = st.columns([3, 1])
    ticker = a.text_input("Ticker del subyacente", "SAN.MC", help="Consulta opcional del subyacente. El contrato y la cotización del warrant se introducen manualmente.").strip().upper()
    if b.button("Consultar subyacente", width="stretch"):
        try:
            with st.spinner("Consultando fuente gratuita…"):
                snapshot = DataFetcher(retries=1, ttl_seconds=300).fetch(ticker)
            if snapshot.status in {"OK", "STALE"}:
                observation = dict(ticker=ticker, price=snapshot.data["price"], currency=snapshot.data["currency"], source=snapshot.source,
                                   observed_at=snapshot.observed_at, status=snapshot.status)
                st.session_state["warrant_underlying"] = observation
                st.session_state["warrant_spot_"+ticker] = float(observation["price"])
                st.session_state["warrant_currency_"+ticker] = observation["currency"]
            else:
                st.error("Fuente no disponible. Puedes introducir un spot manual con su procedencia.")
        except (ValueError, KeyError) as exc:
            st.error(f"No se obtuvo un spot válido: {exc}")
    observed = st.session_state.get("warrant_underlying", {})
    if observed.get("ticker") != ticker:
        observed = {}
    if observed:
        st.caption(f"{observed['ticker']} · {observed['source']} · Consulta {observed['observed_at']} · {observed['status']} · Puede existir retraso")
    with st.form("warrant_contract"):
        st.subheader("Contrato y supuestos de valoración")
        a, b, c = st.columns(3)
        spot = a.number_input("Spot del subyacente", min_value=.001, value=float(observed.get("price", 10.)), key="warrant_spot_"+ticker)
        strike = b.number_input("Strike", min_value=.001, value=10.)
        time = c.number_input("Años hasta vencimiento", min_value=.001, max_value=20., value=1.)
        parity = a.number_input("Paridad: warrants por unidad subyacente", min_value=.0001, value=10.)
        kind = b.selectbox("Derecho", ["call", "put"])
        exercise = c.selectbox("Ejercicio contractual", ["european", "american"])
        vol = a.number_input("Volatilidad anual (%)", min_value=.5, max_value=300., value=25.)/100
        quantity = b.number_input("Cantidad comprada", min_value=1, value=1000)
        quote = c.checkbox("Dispongo de bid y ask del warrant", value=True)
        bid = a.number_input("Bid warrant observado", min_value=0., value=.09)
        ask = b.number_input("Ask warrant observado", min_value=0., value=.11)
        st.caption("Sin bid/ask no se calcula IV, coste de spread ni P&L frente al precio de compra.")
        with st.expander("Tipos, dividendos, divisas y procedencia", expanded=False):
            a, b, c = st.columns(3)
            rate = a.number_input("Tasa cero efectiva anual (%)", min_value=-5., max_value=50., value=3.)/100
            q = b.number_input("Dividend yield continuo (%)", min_value=0., max_value=50., value=0.)/100
            fx = c.number_input("Moneda liquidación por 1 moneda subyacente", min_value=.00001, value=1.)
            underlying_currency = a.text_input("Moneda subyacente", observed.get("currency", "EUR"), key="warrant_currency_"+ticker)
            settlement_currency = b.text_input("Moneda de liquidación", "EUR")
            isin = c.text_input("ISIN del warrant (opcional)")
            issuer = a.text_input("Emisor (opcional)")
            source = st.text_input("Fuente del contrato y bid/ask, con fecha", "Inputs manuales del analista")
        run = st.form_submit_button("Calcular warrant y escenarios", type="primary", width="stretch")
    if run:
        try:
            contract = WarrantContract(strike, time, parity, kind, exercise, underlying_currency.strip().upper(),
                                       settlement_currency.strip().upper(), fx, issuer=issuer, isin=isin, terms_source=source)
            observation = dict(observed, used_for_spot=bool(observed) and spot == observed["price"]) if observed else {}
            result = analyze_warrant(contract, spot=spot, volatility=vol, zero_rate=rate, dividend_yield=q,
                                     bid=bid if quote else None, ask=ask if quote else None, quantity=quantity,
                                     underlying_ticker=ticker, underlying_observation=observation)
            remember_analysis("Warrants", result)
        except ValueError as exc:
            st.error(str(exc))
    analysis = st.session_state.get("warrant_analysis")
    if analysis:
        _result(analysis)
    with st.expander("Productos que requieren otro motor"):
        st.write("Turbos, barreras, inline, quanto y warrants corporativos con dilución no se aproximan como vanilla. El modelo actual tampoco incorpora crédito del emisor ni comisiones.")


def _result(analysis):
    r, c = analysis["result"], analysis["contract"]
    st.divider()
    st.subheader(f"{c.get('isin') or analysis.get('underlying_ticker') or 'Warrant manual'} · {c['kind'].upper()} · {c['exercise_style']}")
    st.caption(f"Resultado de {analysis['observed_at']} · {r['model']} · Liquidación {c['settlement_currency']} · Spot usado {analysis['inputs']['spot']:,.4f} {c['underlying_currency']}")
    a, b, d, e = st.columns(4)
    a.metric("Valor teórico / warrant", f"{r['theoretical_price']:.5f}")
    b.metric("IV del mid bid/ask", f"{r['implied_volatility']:.1%}" if r["implied_volatility"] is not None else "No disponible")
    d.metric("Elasticidad local", f"{r['elasticity']:.2f}×" if r["elasticity"] is not None else "N/D")
    e.metric("Pérdida máxima al ask", f"{r['maximum_long_loss']:,.2f}" if r["maximum_long_loss"] is not None else "Sin ask")
    render_downloads(analysis, "Warrants")
    tabs = st.tabs(["Precio y escenarios", "Riesgo y unidades", "Comprobaciones matemáticas", "Contrato y fuentes"])
    with tabs[0]:
        fig = go.Figure(go.Scatter(x=[s["spot"] for s in r["scenarios"]], y=[s["theoretical_price"] for s in r["scenarios"]], mode="lines+markers", name="Valor teórico", line=dict(color="#147D73")))
        if analysis["inputs"].get("ask") is not None:
            fig.add_hline(y=analysis["inputs"]["ask"], line_dash="dot", annotation_text="Ask de entrada")
        fig.update_layout(template="plotly_white", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", height=330,
                          margin=dict(l=20, r=20, t=25, b=20), xaxis_title="Spot · "+c["underlying_currency"], yaxis_title="Valor / warrant · "+c["settlement_currency"])
        st.plotly_chart(fig, width="stretch")
        st.dataframe(pd.DataFrame(r["scenarios"]).rename(columns={"spot": "Spot simulado", "theoretical_price": "Valor teórico / warrant", "pnl_vs_ask": "P&L posición frente al ask"}), hide_index=True, width="stretch")
        st.caption("Se mantienen plazo, volatilidad y carry. No son previsiones ni probabilidades de rentabilidad.")
    with tabs[1]:
        labels = {"intrinsic_value": "Valor intrínseco / warrant", "time_value": "Valor temporal / warrant", "delta_per_warrant": "Delta / warrant (liquidación por unidad de spot)","gamma_per_warrant":"Gamma / warrant por unidad de spot",
                  "vega_per_vol_point": "Vega / warrant por +1 pp de volatilidad", "entry_break_even_underlying": "Break-even de compra al ask a vencimiento (moneda subyacente)",
                  "spread_cost": "Spread bid/ask / warrant", "hedge_underlying_units": "Unidades subyacentes para compensar delta"}
        st.dataframe(pd.DataFrame([{"Magnitud": label, "Valor": r.get(key)} for key, label in labels.items()]), hide_index=True, width="stretch")
        st.caption("El break-even al mid es una referencia. Una compra entra al ask. El coste máximo indicado excluye comisiones. La cobertura delta cambia con spot y plazo.")
        for note in r["limitations"]:
            st.info(note)
    with tabs[2]:
        st.dataframe(pd.DataFrame(analysis.get("checks",[])),hide_index=True,width="stretch")
        st.caption("Validación: "+analysis.get("validation_status","SNAPSHOT ANTERIOR SIN CASCADA"))
        if r.get("numerical_checkpoints"):
            st.dataframe(pd.DataFrame(r["numerical_checkpoints"]),hide_index=True,width="stretch")
        if analysis.get("validation_status")=="REVIEW_REQUIRED":
            st.warning("Hay comprobaciones que requieren revisión. La ausencia de raíz IV o convergencia no se declara como PASS.")
    with tabs[3]:
        st.dataframe(pd.DataFrame([dict(Condición=k, Valor=str(v)) for k, v in c.items()]), hide_index=True, width="stretch")
        st.subheader("Inputs utilizados, sin depender del formulario actual")
        st.json(analysis["inputs"])
        st.write(analysis.get("underlying_observation") or "Spot manual. No se consultó una fuente de mercado para este cálculo.")
        st.caption("La consulta del subyacente no valida automáticamente el contrato ni la cotización del warrant. El plazo queda fijado en el snapshot; vuelve a calcular para otra fecha.")
