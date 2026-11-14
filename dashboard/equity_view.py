"""All computed layers, evidence and exports for the same equity result."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from dashboard.workspace import LAYER_REQUIREMENTS, STATUS, layer_table, remember_analysis, render_downloads
from visualization.layer_charts import build_charts


def _detail(result, key):
    layer = result["layers"][key]
    st.caption(f"L{key} · {layer['name']} · {STATUS.get(layer['status'], layer['status'])}")
    if layer["status"] != "OK":
        st.info("; ".join(layer.get("warnings", [])) or LAYER_REQUIREMENTS[key])
        return
    scalars = [{"Métrica": k, "Valor": v} for k, v in layer["metrics"].items() if not isinstance(v, (dict, list))]
    if scalars:
        st.dataframe(pd.DataFrame(scalars).astype(str), hide_index=True, width="stretch")
    for key_name, value in layer["metrics"].items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            with st.expander(key_name.replace("_", " ")):
                st.dataframe(pd.DataFrame(value), hide_index=True, width="stretch")
    with st.expander("Método, requisitos y detalle completo", expanded=False):
        st.write(layer.get("methodology", ""))
        st.caption(LAYER_REQUIREMENTS[key])
        for warning in layer.get("warnings", []):
            st.caption(warning)
        st.json(layer["metrics"])


def render_equity_result(result):
    layers, final = result["layers"], result["final"]
    l2 = layers["2"]["metrics"]
    st.divider()
    st.subheader(f"{result['snapshot']['assumptions']['company']} · {result['ticker']}")
    qt = result.get("quote_metadata", {}).get("quote_time")
    when = datetime.fromtimestamp(qt, ZoneInfo("Europe/Madrid")).strftime("%d/%m/%Y %H:%M %Z") if qt else "sin fecha de cotización informada"
    quote_source=result.get("quote_metadata",{}).get("source",result.get("source",""))
    st.caption(f"{result['currency']} · {quote_source} · Cotización: {when} · Snapshot: {result['observed_at']}")
    if result.get("mode") == "illustrative":
        st.warning("DEMO ILUSTRATIVA. No son precios actuales ni datos de una inversión real.")
    cols = st.columns(4)
    cols[0].metric("Precio de referencia", f"{result['price']:,.2f}")
    cols[1].metric("DCF base / Gordon", f"{l2['base_price']:,.2f}" if l2.get("base_price") is not None else "No aplicable")
    cols[2].metric("Valoración combinada", f"{final['target_price']:,.2f}" if final.get("target_price") is not None else "Sin valoración",
                   delta=f"{final['upside']:+.1%}" if final.get("upside") is not None else None)
    cols[3].metric("Cobertura de métodos", f"{final.get('valuation_coverage', 0):.0%}")
    if not final.get("actionable"):
        st.warning("Revisión necesaria: la cobertura y fiabilidad disponibles no sostienen una recomendación firme.")
    render_downloads(result, "Acciones")
    _revise_forecast(result)
    charts = build_charts(result)
    for fig in charts.values():
        fig.update_layout(template="plotly_white", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", font=dict(color="#183047"))
        # White markers belong to the old dark theme.
        for trace in fig.data:
            marker_color = getattr(getattr(trace, "marker", None), "color", None)
            if isinstance(marker_color, str) and marker_color == "#ffffff":
                trace.marker.color = "#183047"
    def plot(key):
        if key in charts:
            st.plotly_chart(charts[key], width="stretch", key="equity_"+key)
    tabs = st.tabs(["Resumen", "Valoración", "Riesgo y mercado", "Señales y bots", "Validación y fuentes"])
    with tabs[0]:
        plot("football_field")
        st.caption("Rangos de valoración bajo supuestos. La dispersión entre modelos no es un intervalo predictivo calibrado.")
        st.subheader("Qué métodos se han utilizado")
        table = layer_table(result)
        st.dataframe(table[["Capa", "Método", "Estado", "Valor por acción", "Peso en valoración"]], hide_index=True, width="stretch", column_config={"Peso en valoración": st.column_config.NumberColumn(format="percent")})
        with st.expander("Requisitos y motivos de activación"):
            st.dataframe(table[["Capa", "Método", "Detalle", "Requisitos"]], hide_index=True, width="stretch")
        st.caption("Monte Carlo y el escenario macro comparten el DCF y se excluyen por defecto como votos de precio independientes. Consulta requisitos y motivos en cada capa.")
        for reason in final.get("reasons", []):
            st.caption(reason)
    with tabs[1]:
        a, b = st.columns(2)
        with a:
            plot("scenarios")
        with b:
            plot("bridge")
        plot("cashflows")
        plot("sensitivity")
        for name, row in l2.get("scenarios", {}).items():
            with st.expander(name.upper()+" · proyección y terminal"):
                frame = pd.DataFrame({k: row[k] for k in ("revenue", "ebit", "nopat", "depreciation", "capex", "delta_nwc", "fcff")})
                frame.index = range(1, len(frame)+1)
                st.dataframe(frame, width="stretch")
                st.caption("Unidad de importes: "+result["snapshot"]["assumptions"]["amount_unit"]+". Índice = año de previsión.")
                st.write({"Gordon / acción": row["target_price"], "Múltiplo / acción": row.get("exit_target_price")})
        for key in ("ddm", "residual_income"):
            with st.expander("DDM multietapa" if key == "ddm" else "Residual Income"):
                if key in l2:
                    st.json(l2[key])
                else:
                    st.info("No activado con los datos y condiciones de este emisor. "+LAYER_REQUIREMENTS["2"])
        with st.expander("Coste de capital y comparación ERP"):
            _detail(result, "3")
            if result.get("erp_comparison"):
                st.dataframe(pd.DataFrame(result["erp_comparison"]).T, width="stretch")
        with st.expander("Comparables"):
            _detail(result, "1")
    with tabs[2]:
        a, b = st.columns(2)
        with a:
            plot("monte_carlo")
        with b:
            plot("gbm_fan")
        with st.expander("Distribuciones y convergencia de Monte Carlo"):
            _detail(result, "4")
        st.subheader("Escenarios de estrés")
        stresses = pd.DataFrame(result.get("stress_scenarios", []))
        for key in ("growth_shift", "margin_shift", "wacc_shift", "terminal_growth_shift", "upside"):
            if key in stresses:
                stresses[key] *= 100
        stresses = stresses.rename(columns={"name": "Escenario", "growth_shift": "Δ crecimiento (pp)", "margin_shift": "Δ margen (pp)", "wacc_shift": "Δ WACC (pp)", "terminal_growth_shift": "Δ g (pp)", "upside": "Upside (%)", "target_price": "Valor / acción"})
        st.dataframe(stresses, hide_index=True, width="stretch")
        st.caption("Experimentos de supuestos sin probabilidades de mercado asignadas.")
        robust=result.get("valuation_robustness",{})
        with st.expander("Qué exige el precio actual y qué supuestos cambian el valor"):
            if robust.get("status")=="OK":
                st.dataframe(pd.DataFrame(robust["reverse_dcf"]),hide_index=True,width="stretch")
                st.dataframe(pd.DataFrame(robust["sensitivities"]),hide_index=True,width="stretch")
                st.caption(robust["interpretation"])
            else:
                st.info(robust.get("reason","No se calculó reverse DCF en este snapshot"))
        for key, label in [("5", "Opciones y volatilidad"), ("6", "Contexto macroeconómico"), ("8", "Bonos y riesgo de crédito")]:
            with st.expander(label):
                if key == "5":
                    plot("iv_quotes")
                _detail(result, key)
    with tabs[3]:
        st.subheader("Seis módulos de señales")
        plot("bots")
        st.dataframe(pd.DataFrame([{k: b.get(k) for k in ("bot", "status", "signal", "confidence", "reason")} for b in result["bots"]["results"]]), hide_index=True, width="stretch")
        st.caption("Consenso y short pueden obtenerse de Yahoo. Noticias, insiders, opciones y narrativa requieren evidencia adicional. Las señales no alteran el precio por defecto.")
        with st.expander("Evidencia cualitativa · L0"):
            _detail(result, "0")
        with st.expander("Scores y aprendizaje estadístico · L7"):
            _detail(result, "7")
        review = result.get("analyst_review", {})
        st.subheader("Revisión redactada por un bot")
        st.caption("Estado: "+review.get("status", "NO SOLICITADA")+" · Modelo: "+review.get("model", "—"))
        if review.get("sections"):
            st.warning("Texto generado que requiere revisión de sus interpretaciones. Las referencias a evidencias no garantizan que las conclusiones sean correctas.")
            for section in review["sections"]:
                st.markdown("**"+section["title"]+"**")
                st.write(section["reasoning_summary"])
                st.caption("Evidencias: "+", ".join(section["evidence_ids"]))
        else:
            st.info("Puedes solicitar la redacción local en los supuestos del análisis online. No se inserta una tesis prefabricada cuando no se ha generado una revisión.")
        with st.expander("Dossier y resultado del redactor"):
            st.json(review)
    with tabs[4]:
        st.subheader("Diez validaciones entre capas")
        nodes = result.get("nodes", [])
        cols = st.columns(4)
        for col, state, label in zip(cols, ["PASS", "WARNING", "FAIL", "SKIPPED"], ["Correctas", "Revisar", "Fallos", "Sin ejecutar"]):
            col.metric(label, str(sum(n["status"] == state for n in nodes)))
        st.dataframe(pd.DataFrame([dict(Nodo=n["node"], Estado=STATUS.get(n["status"], n["status"]), Motivo=n["message"]) for n in nodes]), hide_index=True, width="stretch")
        st.caption("Sin ejecutar no equivale a correcto: puede faltar una capa o un dato requerido.")
        with st.expander("Calidad contable"):
            diag = result.get("diagnostics", {})
            st.dataframe(pd.DataFrame([dict(Métrica=k, Valor=str(v)) for k, v in diag.get("metrics", {}).items()]), hide_index=True, width="stretch")
            for note in diag.get("missing", [])+diag.get("notes", []):
                st.info(note)
            st.caption("Un score adverso no demuestra fraude. La ausencia de datos tampoco demuestra seguridad.")
        with st.expander("Fuentes y conciliación", expanded=True):
            st.dataframe(pd.DataFrame(result.get("sources", [])), hide_index=True, width="stretch")
            st.dataframe(pd.DataFrame(result.get("source_comparisons", [])), hide_index=True, width="stretch")
            hub=result["snapshot"]["data"].get("financial_hub")
            if hub:
                st.subheader("Financial Hub: ficha y conciliación")
                st.dataframe(pd.DataFrame(result["snapshot"]["data"].get("quote_comparisons",[])),hide_index=True,width="stretch")
                st.caption("La fuente subyacente de Financial Hub no se considera independiente de Yahoo sin comprobar su procedencia.")
                with st.expander("Ficha pública recibida"):
                    st.json(hub)
            alignment = result["snapshot"]["data"].get("period_alignment_issues", [])
            if alignment:
                st.warning("Cierres fiscales sin coincidencia exacta: necesitan conciliación.")
                st.dataframe(pd.DataFrame(alignment), hide_index=True, width="stretch")
            for note in result.get("input_warnings", []):
                st.caption(note)
        with st.expander("Pesos, checkpoints y reproducción"):
            plot("weights")
            st.dataframe(pd.DataFrame(result.get("checkpoints", [])), hide_index=True, width="stretch")
            st.json(result.get("reproducibility", {}))
        with st.expander("Todos los supuestos del análisis mostrado"):
            st.json(result["snapshot"]["assumptions"])


def _revise_forecast(result):
    """Re-run the shared pipeline after analyst edits; discard the old prose."""
    from dataclasses import replace
    from hashlib import sha256
    from valuation.serialization import dumps
    from valuation.input_loader import context_from_payload
    from valuation.pipeline import analyze
    ctx = context_from_payload(result)
    m = ctx.assumptions
    input_id = sha256(dumps(result["snapshot"]).encode()).hexdigest()[:16]
    with st.expander("Ajustar previsiones y recalcular este análisis", expanded=False):
        st.caption("Se mantienen las cuentas y cotización del snapshot. La nueva valoración vuelve a ejecutar capas, simulación y validaciones. La opinión anterior del bot no se reutiliza.")
        with st.form("revise_equity_"+input_id):
            a, b, c = st.columns(3)
            erp = a.number_input("ERP revisado (%)", min_value=0., max_value=20., value=float(m.erp*100))/100
            rf = b.number_input("Rf revisado (%)", min_value=-5., max_value=30., value=float(m.rf*100))/100
            kd = c.number_input("Kd revisado (%)", min_value=0., max_value=100., value=float(m.kd*100))/100
            g = a.number_input("g terminal revisado (%)", min_value=-10., max_value=10., value=float(m.g_terminal*100))/100
            multiple = b.number_input("Múltiplo salida revisado (0=sin supuesto)", min_value=0., value=float(ctx.config.exit_multiple or 0))
            beta = c.number_input("Beta revisada", min_value=-5., max_value=5., value=float(m.beta_levered))
            grid = pd.DataFrame({"Año": range(1, m.n_years+1), "Crecimiento (%)": [100*x for x in m.pad(m.growth, .03)], "Margen EBIT (%)": [100*x for x in m.pad(m.ebit_margin, .20)]})
            edited = st.data_editor(grid, disabled=["Año"], hide_index=True, width="stretch", key="forecast_editor_"+input_id)
            run = st.form_submit_button("Recalcular con estas previsiones", type="primary")
        if run:
            try:
                ctx.assumptions = replace(m, erp=erp, rf=rf, kd=kd, beta_levered=beta, g_terminal=g,
                    growth=(edited["Crecimiento (%)"]/100).tolist(), ebit_margin=(edited["Margen EBIT (%)"]/100).tolist())
                ctx.config = replace(ctx.config, equity_risk_premium=erp, exit_multiple=multiple or None)
                ctx.data["analyst_forecast_override"] = "Previsiones revisadas en el dashboard. Datos de mercado y cuentas conservan su fecha original."
                if "revisión de supuestos por analista" not in ctx.source:
                    ctx.source += " | revisión de supuestos por analista"
                with st.spinner("Recalculando capas y controles…"):
                    revised = analyze(ctx)
                remember_analysis("Acciones", revised)
            except (ValueError, KeyError, TypeError) as exc:
                st.error(f"No se ha sustituido el análisis: {exc}")
