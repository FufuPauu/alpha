"""Common navigation, session history, report actions and capability inventory."""
import hashlib
import json
import re
from datetime import datetime

import pandas as pd
import streamlit as st
from valuation.serialization import dumps


LAYER_REQUIREMENTS = {
    "0": "Evidencias cualitativas con procedencia y justificación.",
    "1": "5–15 comparables del mismo sector y moneda, tamaño compatible y fundamentales.",
    "2": "Cuentas, previsiones y coste de capital. DDM: dividendos/payout. RI: patrimonio y ROE.",
    "3": "Rf, ERP, beta, Kd y estructura de capital. FF5: series de factores alineadas.",
    "4": "DCF válido y distribuciones de supuestos. GARCH: serie histórica y activación explícita.",
    "5": "Primas europeas, strikes, plazos y curva cero. SVI/Heston requieren inputs adicionales.",
    "6": "Datos macro fechados. Regresión: observaciones históricas alineadas.",
    "7": "Scores: cuentas suficientes. ML: dataset point-in-time con features, etiquetas y fechas.",
    "8": "Bonos del emisor, precios, flujos y curva. Merton: datos de equity/deuda y volatilidad.",
}
STATUS = {"OK": "Calculado", "SKIPPED": "Faltan datos / no aplicable", "ERROR": "Error", "PASS": "Correcto", "FAIL": "Fallo", "WARNING": "Revisar"}


def apply_style():
    st.markdown("""<style>
    .block-container {max-width:1440px;padding-top:2.2rem;padding-bottom:3rem;}
    h1 {font-size:2rem !important;letter-spacing:-.04em;}
    h2 {font-size:1.45rem !important;letter-spacing:-.025em;}
    h3 {font-size:1.12rem !important;}
    [data-testid="stMetric"] {background:#fff;border:1px solid #dfe6eb;border-radius:10px;padding:16px;}
    [data-testid="stMetricValue"] {font-size:1.7rem;}
    [data-testid="stSidebar"] {border-right:1px solid #dfe6eb;}
    [data-testid="stForm"] {border:1px solid #dfe6eb;border-radius:12px;background:#fff;}
    [data-testid="stTabs"] {margin-top:1.1rem;}
    @media(max-width:700px){.block-container{padding:1rem;} h1{font-size:1.65rem !important;}}
    </style>""", unsafe_allow_html=True)


def remember_analysis(kind, analysis):
    """Keep bounded references to completed runs; never retain a failed run."""
    serialized = dumps(analysis)
    digest = hashlib.sha256(serialized.encode()).hexdigest()[:12]
    name = analysis.get("ticker") if kind == "Acciones" else (analysis.get("contract", {}).get("isin") or analysis.get("underlying_ticker") or "Manual")
    when = datetime.now().strftime("%H:%M:%S")
    history = [h for h in st.session_state.get("analysis_history", []) if h["id"] != digest]
    history.insert(0, dict(id=digest, kind=kind, name=name, time=when, analysis=analysis))
    st.session_state["analysis_history"] = history[:8]
    st.session_state["company_analysis" if kind == "Acciones" else "warrant_analysis"] = analysis
    # Refresh the sidebar in the same interaction as the completed run.
    st.rerun()


def render_history():
    history = st.session_state.get("analysis_history", [])
    if not history:
        st.sidebar.caption("Los análisis terminados aparecerán aquí durante esta sesión.")
        return
    with st.sidebar.expander("Análisis recientes", expanded=False):
        selected = st.selectbox("Volver a un análisis", range(len(history)), format_func=lambda n: f"{history[n]['name']} · {history[n]['kind']} · {history[n]['time']}")
        if st.button("Abrir análisis guardado", width="stretch"):
            entry = history[selected]
            st.session_state["company_analysis" if entry["kind"] == "Acciones" else "warrant_analysis"] = entry["analysis"]
            st.session_state["workspace_section"] = entry["kind"]
            st.rerun()
        st.caption("Hasta 8 análisis. Descarga el JSON para conservarlos fuera de esta sesión.")


@st.cache_data(max_entries=8, show_spinner=False)
def _excel(serialized, kind):
    analysis = json.loads(serialized)
    if kind == "Acciones":
        from reports.company_workbook import build_company_workbook
        return build_company_workbook(analysis)
    from reports.warrant_workbook import build_warrant_workbook
    return build_warrant_workbook(analysis)


def render_downloads(analysis, kind,key_prefix=""):
    serialized = dumps(analysis)
    digest = hashlib.sha256(serialized.encode()).hexdigest()[:12]
    raw_name = analysis.get("ticker") if kind == "Acciones" else (analysis["contract"].get("isin") or analysis.get("underlying_ticker") or "warrant")
    name = re.sub(r"[^a-zA-Z0-9_.-]", "_", raw_name)
    st.caption("INFORME DEL ANÁLISIS MOSTRADO · "+digest)
    buttons = st.columns([1.5, 1, 1])
    try:
        excel=_excel(serialized,kind)
        buttons[0].download_button("Descargar Excel", excel, file_name=f"{name}_{digest}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary", width="stretch", on_click="ignore",key="excel_"+key_prefix+digest)
    except ValueError as exc:
        buttons[0].error("Excel no entregado: "+str(exc))
    buttons[1].download_button("Guardar JSON", serialized, file_name=f"{name}_{digest}.json", mime="application/json", width="stretch", on_click="ignore",key="json_"+key_prefix+digest)
    if kind == "Acciones":
        key = "report_pdf_"+digest
        if key not in st.session_state:
            if buttons[2].button("Preparar PDF", width="stretch",key="prepare_pdf_"+key_prefix+digest):
                from reports.pdf_report import build_layer_report
                with st.spinner("Preparando informe PDF…"):
                    # Only retain the current PDF; history contains the source result.
                    for old in list(st.session_state):
                        if old.startswith("report_pdf_"):
                            del st.session_state[old]
                    st.session_state[key] = build_layer_report(analysis)
                st.rerun()
        else:
            buttons[2].download_button("Descargar PDF", st.session_state[key], file_name=f"{name}_{digest}.pdf", mime="application/pdf", width="stretch", on_click="ignore",key="pdf_"+key_prefix+digest)
    else:
        buttons[2].caption("Excel: contrato, riesgos, escenarios y fuentes del cálculo.")


def layer_table(result):
    weights = result["final"].get("weights", {})
    return pd.DataFrame([{
        "Capa": "L"+str(k), "Método": v["name"], "Estado": STATUS.get(v["status"], v["status"]),
        "Valor por acción": v.get("target_price"), "Peso en valoración": weights.get(str(k), weights.get(int(k), 0)),
        "Detalle": "; ".join(v.get("warnings", [])), "Requisitos": LAYER_REQUIREMENTS.get(str(k), ""),
    } for k, v in result["layers"].items()])


def render_capabilities():
    st.title("Funciones y límites")
    st.write("Este inventario distingue cálculo disponible, datos necesarios y funciones todavía pendientes.")
    st.dataframe(pd.DataFrame([
        ["Acciones", "Online, manual o snapshot", "DCF 3 escenarios, Gordon/salida, bridge, WACC, DDM/RI condicionales, MC, diagnóstico y validación", "Excel 20 hojas, JSON, PDF"],
        ["Warrants vanilla", "Subyacente online opcional; contrato y bid/ask manuales", "BSM europeo / CRR americano, IV, delta, vega, paridad, elasticidad y escenarios", "Excel 3 hojas y JSON"],
        ["Bonos regulares", "Contrato y curva manuales", "Clean/dirty, YTM, duración, DV01, convexidad y flujos", "Vista de laboratorio"],
        ["Opciones europeas", "Contrato, curva y prima manuales", "BSM, Greeks e inversión de IV", "Vista de laboratorio"],
        ["Fondos y cartera", "Activos/pasivos, participaciones y posiciones manuales", "NAV, posiciones largas/cortas y P&L de estrés", "Vista de laboratorio"],
        ["Backtesting", "Series Yahoo o datos sintéticos identificados", "Momentum, costes, selección top N y artefactos de investigación", "Salidas del runner"],
    ], columns=["Instrumento", "Entrada", "Disponible", "Informe"]), hide_index=True, width="stretch")
    st.subheader("Activación de las nueve capas")
    st.dataframe(pd.DataFrame([{"Capa": "L"+k, "Datos necesarios": value} for k, value in LAYER_REQUIREMENTS.items()]), hide_index=True, width="stretch")
    st.info("En Acciones, selecciona Snapshot JSON para aportar comparables, macro, opciones, bonos o un dataset ML. Un método sin datos aparece como no ejecutado, con su motivo.")
    st.subheader("Limitaciones que afectan al uso")
    st.markdown("""
    - Las fuentes gratuitas pueden retrasarse o fallar. No hay feed garantizado en tiempo real ni cadena automática de warrants por ISIN.
    - Los seis módulos de señales necesitan evidencia. El redactor local es experimental y su prosa requiere revisión.
    - El ERP de 2% y las distribuciones de simulación son supuestos. La confianza del modelo no mide su precisión futura.
    - Turbos, barreras, inline, quanto, warrants corporativos con dilución, bonos callable/OAS y una gestión completa de fondos siguen pendientes.
    - No hay ejecución real de órdenes ni optimizador profesional conectado. La carpeta de un módulo no demuestra que esté implementado.
    """)
