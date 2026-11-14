"""Auditable warrant snapshot using the application's existing XLSX backend.

Pricing is calculated by financial_core, including the American tree. Excel
formulas calculate position exposure and P&L, not a second option-pricing model.
"""
from io import BytesIO
import xlsxwriter


def build_warrant_workbook(analysis: dict) -> bytes:
    c, i, r = analysis["contract"], analysis["inputs"], analysis["result"]
    output = BytesIO()
    wb = xlsxwriter.Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    wb.set_properties({"title": "Finding Alphas warrant analysis", "subject": "Dated pricing snapshot"})
    styles = {
        "title": wb.add_format({"bold": True, "font_size": 20, "font_color": "white", "bg_color": "#16324A", "valign": "vcenter"}),
        "head": wb.add_format({"bold": True, "font_color": "white", "bg_color": "#176B63"}),
        "text": wb.add_format({"font_size": 11, "text_wrap": True, "valign": "top"}),
        "number": wb.add_format({"num_format": "#,##0.00000;[Red](#,##0.00000)", "font_color": "#192F45"}),
        "percent": wb.add_format({"num_format": "0.00%;[Red](0.00%)"}),
        "warn": wb.add_format({"text_wrap": True, "bg_color": "#FFF2D5", "font_color": "#744B13", "valign": "top"}),
    }
    sheets = {}
    for name, title in [("Resumen", "Análisis del warrant"), ("Escenarios", "Sensibilidad y payoff"), ("Inputs", "Contrato y datos del análisis")]:
        s = wb.add_worksheet(name)
        sheets[name] = s
        s.hide_gridlines(2)
        s.set_column("A:A", 42)
        s.set_column("B:B", 28)
        s.set_column("C:C", 29)
        s.set_column("D:F", 24)
        s.merge_range("A1:F2", title, styles["title"])
        s.set_row(0, 24)
        s.set_row(1, 24)
        s.freeze_panes(5, 1)
        s.set_landscape()
        s.fit_to_pages(1, 0)
        s.set_tab_color("#176B63")
    def value(s, row, col, v, fmt="text"):
        if v is None:
            s.write_string(row, col, "N/D", styles["text"])
        elif isinstance(v, (float, int)):
            s.write_number(row, col, v, styles[fmt if fmt != "text" else "number"])
        else:
            s.write_string(row, col, str(v), styles["text"])
    s = sheets["Inputs"]
    s.write_row(4, 0, ["Input", "Valor", "Unidad / origen"], styles["head"])
    records = [
        ("Subyacente", analysis.get("underlying_ticker") or "Manual", "Identificador"),
        ("Spot", i["spot"], c["underlying_currency"]),
        ("Volatilidad", i["volatility"], "Anual, decimal"),
        ("Tasa cero", i["zero_rate"], "Efectiva anual, decimal"),
        ("Dividend yield", i["dividend_yield"], "Continuo anual, decimal"),
        ("Bid", i.get("bid"), c["settlement_currency"]+" / warrant"),
        ("Ask", i.get("ask"), c["settlement_currency"]+" / warrant"),
        ("Cantidad", i["quantity"], "Warrants comprados"),
        ("Strike", c["strike"], c["underlying_currency"]),
        ("Plazo", c["time_years"], "Años desde el snapshot"),
        ("Paridad", c["parity"], "Warrants por unidad subyacente"),
        ("Derecho", c["kind"], "call / put"),
        ("Ejercicio", c["exercise_style"], "european / american"),
        ("FX", c["settlement_per_underlying_fx"], c["settlement_currency"]+" por "+c["underlying_currency"]),
        ("ISIN", c.get("isin", ""), "Contrato"),
        ("Emisor", c.get("issuer", ""), "Contrato"),
        ("Fuente del contrato y cotización", c["terms_source"], "Declarada por el analista"),
        ("Fecha del cálculo UTC", analysis["observed_at"], "Snapshot fijo"),
        ("Origen del spot utilizado", analysis.get("underlying_observation", {}).get("source", "Manual") if analysis.get("underlying_observation", {}).get("used_for_spot") else "Manual / modificado por analista", "Input utilizado"),
        ("Fecha consulta spot", analysis.get("underlying_observation", {}).get("observed_at", "N/D"), "No equivale a la fecha del bid/ask"),
    ]
    refs = {}
    for row, (label, v, unit) in enumerate(records, 5):
        s.write_string(row, 0, label, styles["text"])
        value(s, row, 1, v, "percent" if label in {"Volatilidad", "Tasa cero", "Dividend yield"} else "number")
        s.write_string(row, 2, unit, styles["text"])
        s.set_row(row, 32 if label.startswith("Fuente") else 24)
        refs[label] = f"'Inputs'!B{row+1}"
    s.merge_range("A28:F30", "Snapshot del motor compartido. Para cambiar contrato, spot, volatilidad o tipos, recalcula en Finding Alphas y descarga otro informe. Los precios del árbol americano no se recalculan dentro de Excel.", styles["warn"])
    s.write_row(32,0,["Comprobación","Estado","Detalle"],styles["head"])
    for row,check in enumerate(analysis.get("checks",[]),33):
        s.write_string(row,0,check["check"],styles["text"])
        s.write_string(row,1,check["status"],styles["text"])
        s.merge_range(row,2,row,5,check["detail"],styles["text"])
        s.set_row(row,34)
    s = sheets["Resumen"]
    s.merge_range("A4:F4", f"{analysis.get('underlying_ticker') or 'Subyacente manual'} · {c['kind']} · {r['model']} · {c['settlement_currency']}", styles["text"])
    s.write_row(5, 0, ["Magnitud", "Resultado", "Unidad / interpretación"], styles["head"])
    metrics = [
        ("Valor teórico por warrant", "theoretical_price", c["settlement_currency"]+" / warrant"),
        ("Valor intrínseco", "intrinsic_value", c["settlement_currency"]+" / warrant"),
        ("Valor temporal", "time_value", c["settlement_currency"]+" / warrant"),
        ("IV del mid bid/ask", "implied_volatility", "Volatilidad anual implícita"),
        ("Delta por warrant", "delta_per_warrant", "Moneda liquidación por movimiento de 1 en spot"),
        ("Vega por +1 pp de volatilidad", "vega_per_vol_point", c["settlement_currency"]+" / warrant"),
        ("Elasticidad local al mid", "elasticity", "Variación relativa local"),
        ("Break-even de compra al ask", "entry_break_even_underlying", c["underlying_currency"]+" a vencimiento; sin comisiones"),
        ("Spread por warrant", "spread_cost", c["settlement_currency"]+" / warrant"),
        ("Pérdida máxima de compra al ask", "maximum_long_loss", c["settlement_currency"]+"; sin comisiones"),
        ("Cobertura en unidades subyacentes", "hedge_underlying_units", "Unidades para compensar delta"),
        ("Gamma por warrant", "gamma_per_warrant", "Cambio de delta por unidad de spot"),
    ]
    for row, (label, key, unit) in enumerate(metrics, 6):
        s.write_string(row, 0, label, styles["text"])
        value(s, row, 1, r.get(key), "percent" if key == "implied_volatility" else "number")
        s.write_string(row, 2, unit, styles["text"])
        s.set_row(row, 32)
    s.write_formula("B17",f"=-B11*{refs['Cantidad']}/{refs['FX']}",styles["number"],r["hedge_underlying_units"])
    s.write_string(18, 0, "Valor teórico de la posición", styles["text"])
    s.write_formula(18, 1, f"=B7*{refs['Cantidad']}", styles["number"], r["theoretical_price"]*i["quantity"])
    # Pricing remains a snapshot. Expose edits rather than letting old model
    # values look freshly recalculated after someone changes a source cell.
    checks = []
    pricing_labels = {"Spot", "Volatilidad", "Tasa cero", "Dividend yield", "Bid", "Ask", "Cantidad", "Strike", "Plazo", "Paridad", "Derecho", "Ejercicio", "FX"}
    for label, original, _ in records:
        if label in pricing_labels:
            literal = str(original) if isinstance(original, (int, float)) else '"'+str(original if original is not None else "N/D").replace('"', '""')+'"'
            checks.append(refs[label]+"="+literal)
    s.write_string(19, 0, "Estado de los inputs del informe", styles["text"])
    formula = '=IF(AND('+','.join(checks)+'),"SNAPSHOT ORIGINAL","INPUTS MODIFICADOS: RECALCULAR EN LA APP")'
    s.merge_range("B20:F20", "", styles["warn"])
    s.write_formula(19, 1, formula, styles["warn"], "SNAPSHOT ORIGINAL")
    s.set_row(19, 32)
    s.write_string(20,0,"Exposición equivalente en subyacentes",styles["text"])
    exposure=r.get("delta_equivalent_underlying_units",-r["hedge_underlying_units"])
    s.write_formula("B21",f"=B11*{refs['Cantidad']}/{refs['FX']}",styles["number"],exposure)
    for row, note in enumerate(r["limitations"]+["Escenarios a plazo y volatilidad constantes. No son probabilidades ni rentabilidades esperadas.", "Break-even al mid es una referencia. Para una compra, el coste de entrada es el ask."]):
        s.merge_range(row+21, 0, row+21, 5, note, styles["warn"])
        s.set_row(row+21, 34)
    s = sheets["Escenarios"]
    s.merge_range("A4:F4", "Precio teórico hoy: se mantienen plazo, volatilidad y carry. Payoff: ejercicio a vencimiento.", styles["text"])
    s.write_row(5, 0, ["Spot simulado", "Precio teórico hoy", "P&L hoy vs ask", "Payoff a vencimiento", "P&L vencimiento vs ask"], styles["head"])
    sign = 1 if c["kind"] == "call" else -1
    for row, record in enumerate(r["scenarios"], 6):
        nr = row+1
        value(s, row, 0, record["spot"])
        value(s, row, 1, record["theoretical_price"])
        if i.get("ask") is not None:
            s.write_formula(row, 2, f"=(B{nr}-{refs['Ask']})*{refs['Cantidad']}", styles["number"], record["pnl_vs_ask"])
        else:
            value(s, row, 2, None)
        payoff = max(sign*(record["spot"]-c["strike"]), 0)*c["settlement_per_underlying_fx"]/c["parity"]
        s.write_formula(row, 3, f"=MAX({sign}*(A{nr}-{refs['Strike']}),0)*{refs['FX']}/{refs['Paridad']}", styles["number"], payoff)
        if i.get("ask") is not None:
            s.write_formula(row, 4, f"=(D{nr}-{refs['Ask']})*{refs['Cantidad']}", styles["number"], (payoff-i["ask"])*i["quantity"])
        else:
            value(s, row, 4, None)
        s.set_row(row, 26)
    chart = wb.add_chart({"type": "scatter", "subtype": "straight_with_markers"})
    for column, label in [(1, "Precio teórico hoy"), (3, "Payoff a vencimiento")]:
        chart.add_series({"name": label, "categories": ["Escenarios", 6, 0, 10, 0], "values": ["Escenarios", 6, column, 10, column]})
    chart.set_title({"name": "Valor por warrant frente al spot"})
    chart.set_x_axis({"name": "Spot ("+c["underlying_currency"]+")"})
    chart.set_y_axis({"name": c["settlement_currency"]+" / warrant"})
    chart.set_legend({"position": "bottom"})
    s.insert_chart("A14", chart, {"x_scale": 1.5, "y_scale": 1.3})
    research=analysis.get("research")
    optional=[]
    if research:
        def research_sheet(name,title,note):
            optional.append(name)
            ws=wb.add_worksheet(name);ws.hide_gridlines(2);ws.set_column(0,0,39);ws.set_column(1,10,20)
            ws.merge_range("A1:H2",title,styles["title"]);ws.merge_range("A3:H4",note,styles["warn"])
            ws.set_row(2,28);ws.set_row(3,28);ws.freeze_panes(6,1);ws.set_landscape();ws.fit_to_pages(1,0)
            return ws
        m=research_sheet("Modelos","Contraste de modelos y discretización","Precios Q bajo los mismos inputs. Monte Carlo europeo no valora ejercicio anticipado; sus intervalos miden ruido numérico.")
        m.write_row(5,0,["Modelo","Ejercicio","Precio","Diferencia contrato","SE Monte Carlo","IC95 bajo","IC95 alto","Pasos / paths","Definición"],styles["head"])
        for row,item in enumerate(research.get("model_comparison",[]),6):
            ci=item.get("ci95") or [None,None]
            values=[item.get("model"),item.get("exercise"),item.get("price"),item.get("difference_to_contract"),item.get("standard_error"),*ci,item.get("steps",item.get("paths")),item.get("qualification")]
            for col,v in enumerate(values):value(m,row,col,v)
            m.set_row(row,44)
        p=research_sheet("Probabilidades","Probabilidades: medida y supuesto","Q no es probabilidad real de ganar. P bootstrap repite un régimen pasado y no está validado como pronóstico. No mezclar ni promediar medidas.")
        p.write_row(5,0,["Medida / modelo","ITM vencimiento","Beneficio vencimiento","P&L esperado","P&L mediano","VaR95 pérdida","ES95 pérdida","Horizonte sesiones"],styles["head"])
        pq=research.get("probabilities",{}).get("q",{})
        p.write_string(6,0,"Q: distribución de valoración",styles["text"])
        for col,key in [(1,"itm"),(2,"profit_at_expiry")]:value(p,6,col,pq.get(key),"percent")
        ph=research.get("probabilities",{}).get("p_historical",{})
        for row,model in enumerate(ph.get("models",[]),8):
            p.write_string(row,0,model["name"],styles["text"])
            for col,key in enumerate(["itm","profit_at_expiry","expected_pnl","median_pnl","var95","es95"],1):value(p,row,col,model.get(key),"percent" if col<3 else "number")
            value(p,row,7,ph.get("horizon_sessions"))
        p.merge_range("A14:H16",ph.get("definition") or ph.get("reason") or "P no disponible",styles["warn"])
        p.merge_range("A18:H20",pq.get("definition") or "",styles["warn"])
        surface=research.get("surface",{})
        g=research_sheet("Superficies","Precio por spot, volatilidad y tiempo",surface.get("definition","")[:1000])
        g.set_column(1,22,13)
        spots=surface.get("spots",[])
        g.write_row(5,0,["Volatilidad / spot"]+spots,styles["head"])
        for row,(vol,prices) in enumerate(zip(surface.get("volatilities",[]),surface.get("prices",[])),6):
            g.write_number(row,0,vol,styles["percent"])
            for col,v in enumerate(prices,1):value(g,row,col,v)
        if spots and surface.get("prices"):g.conditional_format(6,1,5+len(surface["prices"]),len(spots),{"type":"3_color_scale"})
        start=9+len(surface.get("prices",[]));g.write_row(start,0,["Años restantes / spot"]+spots,styles["head"])
        for row,(time,prices) in enumerate(zip(surface.get("times_years",[]),surface.get("time_prices",[])),start+1):
            g.write_number(row,0,time,styles["number"])
            for col,v in enumerate(prices,1):value(g,row,col,v)
        for name,title,key,columns in [
            ("Research_Spot","Delta, gamma y valor frente al spot","spot_scenarios",[("spot","Spot"),("price","Precio"),("intrinsic","Intrínseco"),("delta","Delta"),("gamma","Gamma"),("pnl_vs_entry","P&L vs prima")]),
            ("Research_Tiempo","Valor y theta frente al plazo","term_structure",[("time_years","Años restantes"),("price","Precio"),("theta_per_day","Theta / día")])]:
            ws=research_sheet(name,title,"Snapshots del mismo núcleo. FX constante, sin crédito del emisor, financiación ni comisiones; prima asumida si no hay ask.")
            ws.write_row(5,0,[label for _,label in columns],styles["head"])
            for row,item in enumerate(research.get(key,[]),6):
                for col,(field,_) in enumerate(columns):value(ws,row,col,item.get(field))
    wb.close()
    from reports.export_checks import validate_xlsx
    return validate_xlsx(output.getvalue(),["Resumen","Escenarios","Inputs"]+optional)
