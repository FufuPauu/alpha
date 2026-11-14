"""One equity workspace for online, manual and imported layered analyses."""
from dataclasses import replace
import json

import pandas as pd
import streamlit as st
from config.valuation import ValuationConfig
from data.research_service import company_context
from dashboard.workspace import remember_analysis
from layers.contracts import AnalysisContext
from subjectivity.analyst_bot import generate_review, installed
from valuation.demo import demo_context
from valuation.input_loader import context_from_payload
from valuation.models import DCFAssumptions, DiscountConvention
from valuation.pipeline import analyze


def render_company():
    st.title("Análisis de acciones")
    st.caption("Empresa, previsiones, nueve capas de análisis y sus informes en un mismo espacio.")
    mode = st.radio("Origen del análisis", ["Mercado online", "Manual", "Snapshot JSON", "Demo ilustrativa"], horizontal=True, key="equity_input_mode")
    try:
        if mode == "Mercado online":
            _online()
        elif mode == "Manual":
            _manual()
        elif mode == "Snapshot JSON":
            _import()
        else:
            st.info("La demo usa datos y empresas de ejemplo. No representa cotizaciones actuales.")
            if st.button("Abrir demo de las nueve capas", type="primary"):
                remember_analysis("Acciones", analyze(demo_context(ValuationConfig(simulations=5000, exit_multiple=10.))))
    except Exception as exc:
        st.error(f"No se pudo completar el nuevo análisis: {exc}")
        if st.session_state.get("company_analysis"):
            st.caption("Abajo se conserva el último análisis terminado, con su ticker y fecha originales.")
    result = st.session_state.get("company_analysis")
    if result is None:
        st.info("Introduce el ticker y pulsa Analizar empresa. Después podrás revisar métodos, riesgos y fuentes, y descargar Excel, JSON o PDF.")
        with st.expander("Qué se conecta al introducir un ticker"):
            st.write("Yahoo aporta precio y cuentas. Se intenta contrastar SEC y obtener Rf USD gratuito. DCF, coste de capital, simulación y controles usan esos datos y los supuestos visibles. Comparables, macro, opciones, bonos y ML necesitan información adicional: puedes aportarla mediante Snapshot JSON.")
        return
    from dashboard.equity_view import render_equity_result
    render_equity_result(result)


def _online():
    with st.form("online_company"):
        a, b, c = st.columns([2, 1, 1])
        ticker = a.text_input("Ticker de cotización", "AAPL", key="equity_ticker", help="AAPL, MSFT, SAN.MC, OR.PA… Moneda obtenida del proveedor.")
        horizon = b.selectbox("Años de previsión", [5, 8, 10], index=1)
        simulations = c.selectbox("Simulaciones", [5000, 10000, 50000, 100000, 500000], index=1)
        with st.expander("Supuestos del modelo y fuentes", expanded=False):
            a, b, c = st.columns(3)
            automatic = a.checkbox("Rf USD automático gratuito", value=True)
            rf = a.number_input("Rf manual (%)", min_value=-2., max_value=30., value=4., step=.1, disabled=automatic)/100
            erp = b.number_input("ERP (%) · supuesto del analista", min_value=0., max_value=20., value=2., step=.25)/100
            kd = c.number_input("Kd pre-tax (%) · supuesto del analista", min_value=0., max_value=50., value=5.5, step=.1)/100
            terminal = a.number_input("Crecimiento perpetuo (%)", min_value=-2., max_value=6., value=2., step=.25)/100
            multiple = b.number_input("EV/EBITDA salida (0=sin supuesto)", min_value=0., max_value=100., value=10.)
            cik = c.text_input("CIK SEC opcional")
            sec = a.checkbox("Contrastar con SEC", value=True)
            bot = b.checkbox("Redacción experimental del bot local", value=False, disabled=not installed(), help="Puede tardar y cometer errores de interpretación. La prosa no modifica la valoración.")
            refresh = c.checkbox("Forzar actualización de mercado", value=False)
            hub_url = st.text_input("Ficha de Financial Hub (opcional)",key="equity_hub_url",help="https://financial-hub.es/stock/ISIN?listingId=… Lectura de snapshot público, sin clave.")
            hub_price = st.checkbox("Usar su precio si identidad, moneda y fechas son comparables",value=False)
            distribution = st.selectbox("Distribución de incertidumbre DCF",["normal","student_t"],help="Student-t normalizada y limitada a ±6σ para mantener momentos finitos. Supuesto, no calibración predictiva.")
            st.caption("El Rf debe corresponder a la moneda de los flujos. Para otra moneda, desactiva el automático USD. ERP 2% es un supuesto editable. El snapshot puede reutilizarse cinco minutos; el proveedor puede tener retraso adicional.")
        run = st.form_submit_button("Analizar empresa", type="primary", width="stretch")
    if run:
        with st.status("Consultando precio, cuentas y fuentes…", expanded=True) as progress:
            cfg = ValuationConfig(equity_risk_premium=erp, simulations=simulations, exit_multiple=multiple or None,mc_distribution=distribution)
            ctx = company_context(ticker.strip().upper(), cfg, risk_free_rate=None if automatic else rf,
                                  cost_of_debt=kd, refresh=refresh, verify_sec=sec, cik=cik or None,
                                  financial_hub_url=hub_url or None,financial_hub_price=hub_price)
            ctx.assumptions = replace(ctx.assumptions, n_years=horizon, g_terminal=terminal)
            st.write("Calculando valoración, riesgos y verificaciones…")
            result = analyze(ctx)
            if bot:
                st.write("Generando prosa experimental sobre las evidencias…")
                result["analyst_review"] = generate_review(result)
            progress.update(label="Análisis disponible", state="complete", expanded=False)
            remember_analysis("Acciones", result)


def _manual():
    st.caption("Importes y acciones en millones compatibles. Los números iniciales son supuestos ilustrativos editables.")
    with st.form("manual_company"):
        a, b, c = st.columns(3)
        ticker = a.text_input("Ticker manual", "MANUAL")
        currency = b.selectbox("Moneda de flujos", ["USD", "EUR", "GBP", "JPY", "CHF"])
        horizon = c.selectbox("Horizonte manual", [5, 8, 10], index=1)
        price = a.number_input("Precio por acción", min_value=.01, value=40.)
        revenue = b.number_input("Ingresos base (millones)", min_value=.01, value=1000.)
        shares = c.number_input("Acciones básicas (millones)", min_value=.001, value=100.)
        growth = a.number_input("Crecimiento inicial (%)", min_value=-90., max_value=200., value=8.)/100
        margin = b.number_input("Margen EBIT (%)", min_value=-100., max_value=100., value=20.)/100
        terminal = c.number_input("g terminal (%)", min_value=-5., max_value=8., value=2.)/100
        with st.expander("Capital, reinversión y bridge", expanded=False):
            a, b, c = st.columns(3)
            rf = a.number_input("Rf de la moneda (%)", min_value=-2., max_value=30., value=4.)/100
            erp = b.number_input("ERP manual (%)", min_value=0., max_value=20., value=2.)/100
            kd = c.number_input("Kd marginal (%)", min_value=0., max_value=50., value=5.5)/100
            beta = a.number_input("Beta apalancada", min_value=-5., max_value=5., value=1.1)
            tax = b.number_input("Tasa fiscal marginal (%)", min_value=0., max_value=100., value=25.)/100
            multiple = c.number_input("Múltiplo de salida (0=sin supuesto)", min_value=0., value=10.)
            debt = a.number_input("Deuda bruta / valor mercado (millones)", min_value=0., value=1000.)
            cash = b.number_input("Caja (millones)", min_value=0., value=400.)
            leases = c.number_input("Leases (millones)", min_value=0., value=0.)
            da = a.number_input("D&A / ventas (%)", min_value=0., max_value=100., value=4.)/100
            capex = b.number_input("Capex / ventas (%)", min_value=0., max_value=100., value=5.)/100
            nwc = c.number_input("NWC operativo / ventas (%)", min_value=-100., max_value=100., value=8.)/100
            discount = a.selectbox("Convención de descuento", ["year_end", "mid_year"])
        run = st.form_submit_button("Ejecutar análisis manual", type="primary", width="stretch")
    if run:
        m = DCFAssumptions(ticker=ticker.upper(), company=ticker.upper(), currency=currency, amount_unit="millions", n_years=horizon,
            revenue0=revenue, growth=[growth+(terminal-growth)*j/(horizon-1) for j in range(horizon)], ebit_margin=[margin]*horizon,
            shares_basic=shares, market_price=price, equity_value_market=price*shares, debt_value_market=debt, gross_debt=debt,
            cash=cash, lease_pv=leases, rf=rf, erp=erp, kd=kd, beta_levered=beta, tax_rate=tax, g_terminal=terminal,
            da_pct_sales=da, capex_pct_sales=capex, nwc_pct_sales=nwc, nwc0=nwc*revenue, deferred_revenue0=0.,
            options_rsu=0., sbc_proceeds=0., discount=DiscountConvention(discount))
        remember_analysis("Acciones", analyze(AnalysisContext(m, ValuationConfig(equity_risk_premium=erp, simulations=5000, exit_multiple=multiple or None),
                                                             source="Supuestos manuales del analista", data_quality=.65)))


def _import():
    st.write("Carga un JSON exportado para revisar su resultado o recalcular el snapshot. El contexto puede incluir comparables, macro, opciones, bonos y datasets ML.")
    upload = st.file_uploader("Snapshot / summary JSON", type=["json"], key="company_upload")
    operation = st.radio("Uso del archivo", ["Abrir resultado guardado", "Recalcular desde sus inputs"], horizontal=True)
    if st.button("Abrir snapshot", type="primary"):
        if upload is None:
            raise ValueError("Selecciona un archivo JSON")
        if upload.size > 10_000_000:
            raise ValueError("El JSON supera 10 MB")
        payload = json.loads(upload.getvalue())
        if operation == "Abrir resultado guardado":
            required = {"snapshot", "layers", "final", "ticker", "nodes", "bots", "observed_at", "price", "currency"}
            if not required.issubset(payload):
                raise ValueError("Este archivo no contiene un resultado completo de acciones. Selecciona recalcular para un contexto de inputs.")
            result = payload
        else:
            with st.spinner("Recalculando todas las capas con los inputs del archivo…"):
                result = analyze(context_from_payload(payload))
        remember_analysis("Acciones", result)
