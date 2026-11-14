"""Plotly figures shared by Streamlit and offline HTML exports."""
import plotly.graph_objects as go

COLORS = dict(PASS="#28c998", WARNING="#f3b84b", FAIL="#ee6474", SKIPPED="#718096")


def _style(fig, title, x="", y=""):
    fig.update_layout(template="plotly_dark", title=title, paper_bgcolor="#101c2e", plot_bgcolor="#101c2e",
                      font=dict(family="Arial", color="#dce6f3"), xaxis_title=x, yaxis_title=y,
                      margin=dict(l=24, r=24, t=50, b=24), height=360)
    return fig


def build_charts(result):
    charts, layers = {}, result["layers"]
    amount_label = result["snapshot"]["assumptions"].get("amount_unit", "compatible units")
    final = result["final"]
    if final.get("upside") is not None:
        up = final["upside"]*100
        fig = go.Figure(go.Indicator(mode="gauge+number", value=up, number={"suffix": "%"},
             gauge=dict(axis=dict(range=[min(-50, up-10), max(50, up+10)]), bar=dict(color="#28c998"),
                        steps=[dict(range=[-50, -10], color="#64313d"), dict(range=[-10, 10], color="#635435"), dict(range=[10, max(50, up+10)], color="#1d5149")])) )
        charts["upside"] = _style(fig, "Upside consolidado · escenario de valoración")
    fig = go.Figure()
    for key, layer in layers.items():
        if layer.get("target_price") is None or layer["status"] != "OK":
            continue
        target = layer["target_price"]
        low, high = layer["metrics"].get("target_range", [target, target])
        label = f"L{key} · {layer['name']}"
        fig.add_trace(go.Scatter(x=[low, high], y=[label, label], mode="lines", line=dict(width=13), name=label, showlegend=False))
        fig.add_trace(go.Scatter(x=[target], y=[label], mode="markers", marker=dict(size=10, color="#ffffff"), showlegend=False))
    fig.add_vline(x=result["price"], line_dash="dot", line_color="#f3b84b", annotation_text="Precio de referencia")
    charts["football_field"] = _style(fig, "Rangos por modelo", f"Precio por acción · {result['currency']}")
    labels = [f"L{k}" for k in layers]
    confidence = [layers[k]["confidence"]*100 for k in layers]
    fig = go.Figure(go.Scatterpolar(r=confidence+confidence[:1], theta=labels+labels[:1], fill="toself", line_color="#28c998"))
    fig.update_layout(polar=dict(radialaxis=dict(range=[0, 100])))
    charts["layer_confidence"] = _style(fig, "Confianza de inputs/metodología · no precisión predictiva")
    l2 = layers.get("2", {}).get("metrics", {})
    if "scenarios" in l2:
        scenarios = l2["scenarios"]
        fig = go.Figure(go.Bar(x=list(scenarios), y=[v["target_price"] for v in scenarios.values()]))
        charts["scenarios"] = _style(fig, "Escenarios fundamentales", "Escenario", f"Precio · {result['currency']}")
        sens = l2["sensitivity"]
        fig = go.Figure(go.Heatmap(x=[x*100 for x in sens["growth"]], y=[x*100 for x in sens["wacc"]],
                                  z=sens["prices"], colorscale="RdYlGn", colorbar=dict(title=result["currency"])))
        charts["sensitivity"] = _style(fig, "Sensibilidad DCF", "Crecimiento terminal (%)", "WACC (%)")
        b = l2["bridge"]
        fig = go.Figure(go.Waterfall(x=["EV", "Caja", "Deuda", "Leases", "Pensiones", "Minorías", "Asociadas", "Activos no operativos", "NOL", "Equity"],
            measure=["absolute"]+["relative"]*8+["total"],
            y=[b["ev"], b["cash"], -b["debt"], -b["leases"], -b["pension"], -b["minorities"], b["associates"], b.get("non_operating_assets",0.), b["nol_pv"], 0],
            increasing=dict(marker_color="#28c998"), decreasing=dict(marker_color="#ee6474")))
        charts["bridge"] = _style(fig, "Puente de valor operativo a accionistas", "", f"{amount_label} · {result['currency']}")
        base = scenarios["base"]
        fig = go.Figure()
        fig.add_bar(x=list(range(1, len(base["fcff"])+1)), y=base["fcff"], name="FCFF")
        fig.add_scatter(x=list(range(1, len(base["fcff"])+1)), y=base["pv_fcff"], name="PV FCFF")
        charts["cashflows"] = _style(fig, "Flujos explícitos y valor presente", "Año", f"{amount_label} · {result['currency']}")
    mc = layers.get("4", {}).get("metrics", {})
    if mc.get("price_samples"):
        fig = go.Figure(go.Histogram(x=mc["price_samples"], nbinsx=70, marker_color="#5d9de9"))
        fig.add_vline(x=result["price"], line_color="#f3b84b", line_dash="dot")
        charts["monte_carlo"] = _style(fig, "Incertidumbre DCF · muestra de draws asumidos", f"Precio · {result['currency']}", "Frecuencia")
    if mc.get("gbm_fan"):
        fig = go.Figure()
        for idx, name in ((0, "P05"), (4, "P95"), (1, "P25"), (3, "P75"), (2, "Mediana")):
            fig.add_scatter(x=mc["gbm_horizons_years"], y=mc["gbm_fan"][idx], name=name, mode="lines")
        charts["gbm_fan"] = _style(fig, "GBM bajo P · parámetros históricos", "Años", f"Precio · {result['currency']}")
    rows = layers.get("5", {}).get("metrics", {}).get("quotes", [])
    if rows:
        calls = [r for r in rows if r["kind"] == "call"]
        fig = go.Figure(go.Scatter3d(x=[r["strike"] for r in calls], y=[r["time_years"] for r in calls],
                                   z=[r["iv"]*100 for r in calls], mode="markers", marker=dict(size=4, color=[r["iv"] for r in calls], colorscale="Viridis")))
        fig.update_layout(scene=dict(xaxis_title="Strike", yaxis_title="Años", zaxis_title="IV (%)"))
        charts["iv_quotes"] = _style(fig, "IV europea · quotes sin superficie calibrada")
    bots = [r for r in result["bots"]["results"] if r["status"] == "OK"]
    if bots:
        fig = go.Figure(go.Bar(x=[r["signal"] for r in bots], y=[r["bot"] for r in bots], orientation="h", marker_color="#5d9de9"))
        fig.update_xaxes(range=[-1, 1])
        charts["bots"] = _style(fig, "Señales subjetivas con evidencia", "Score [-1, +1]")
    fig = go.Figure(go.Bar(x=list(final.get("weights", {})), y=[w*100 for w in final.get("weights", {}).values()], marker_color="#28c998"))
    charts["weights"] = _style(fig, "Pesos efectivos del ensemble", "Capa", "Peso (%)")
    return charts
