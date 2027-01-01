from base64 import b64decode
from datetime import date
from io import BytesIO
import json

from finding_alphas.research.financial_hub import STATUS_LABELS


def excel(snapshot):
    import xlsxwriter

    output = BytesIO()
    with xlsxwriter.Workbook(output, {"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False}) as book:
        header = book.add_format({"bold":True,"bg_color":"#132640","font_color":"white"})
        percent = book.add_format({"num_format":"0.0%"})
        money = book.add_format({"num_format":"#,##0.00"})
        whole = book.add_format({"num_format":"#,##0"})
        summary = book.add_worksheet("Resumen")
        summary.set_column(0,0,28)
        summary.set_column(1,1,48)
        summary.write_row(0,0,["Indicador","Valor"],header)
        valuation = snapshot["valuation"]
        quote = snapshot.get("quote") or {}
        dcf = valuation.get("method") == "FCFF" and valuation.get("status") == "COMPLETE"
        data = {"Instrumento":snapshot["symbol"],"Emisor":snapshot["name"],"Fecha del análisis":snapshot["as_of"],
                "Moneda de informes":snapshot["reporting_currency"],"Método":valuation.get("method"),
                "Precio observado":float(quote["price"]) if quote.get("price") is not None else None,"Divisa observada":quote.get("currency"),
                "Valor estimado":valuation.get("price"),"Potencial del modelo":valuation.get("upside"),
                "Estado":valuation["status"],"Motivo":valuation.get("reason")}
        for i,(label,value) in enumerate(data.items(),1):
            summary.write(i,0,label)
            if dcf and label in ("Valor estimado", "Potencial del modelo"):
                cell = "B9" if label == "Valor estimado" else "B10"
                active_price = _comparison_price(snapshot)
                cached = value if cell == "B9" or active_price is not None else "N/D"
                summary.write_formula(i,1,f"=DCF!{cell}",percent if cell == "B10" else money,cached)
            else:
                style = percent if label == "Potencial del modelo" else money if label in {"Precio observado","Valor estimado"} else None
                summary.write(i,1,value,style)
        for name, rows in (
            ("Proyección", valuation.get("projections",[])),
            ("Escenarios", [dict(scenario=k,**v) for k,v in valuation.get("scenarios",{}).items()]),
            ("Fuentes", [dict(metric=k,**v) if "metric" not in v else v for year in snapshot["annual"]
                        for k,v in year["observations"].items()]),
        ):
            sheet = book.add_worksheet(name)
            if rows:
                keys = list(rows[0])
                sheet.write_row(0,0,keys,header)
                sheet.freeze_panes(1,0)
                for col, key in enumerate(keys):
                    width = {"tag":58,"source":76,"metric":29,"value":23,"accession":24,"year":12}.get(key,20)
                    style = (percent if key in {"terminal_share","growth","margin","discount_rate","roe"}
                             else money if key in {"price","present_value","revenue","fcff","ev","equity","terminal_pv"}
                             else whole if key == "value" else None)
                    sheet.set_column(col,col,width,style)
                sheet.autofilter(0,0,len(rows),len(keys)-1)
                for i,row in enumerate(rows,1):
                    sheet.write_row(i,0,[row.get(k) for k in keys])
        if snapshot.get("thesis"):
            t,macro = snapshot["thesis"],snapshot["macro"]
            sheet = book.add_worksheet("Tesis")
            sheet.set_column(0,4,22)
            sheet.write_row(0,0,["Escenario","Valor","Peso de opinión","Contribución"],header)
            for i,key in enumerate(("BAJISTA","BASE","ALCISTA"),1):
                value = valuation["scenarios"][key]["price"]
                sheet.write(i,0,key)
                sheet.write(i,1,value,money)
                sheet.write(i,2,t["weights"][key],percent)
                sheet.write_formula(i,3,f"=B{i+1}*C{i+1}",money,value*t["weights"][key])
            sheet.write_row(5,0,["Lectura","Valor","Peso final"],header)
            sheet.write_column("A7",["Objetiva","Subjetiva","Conjunta","Frente al cierre"])
            sheet.write_formula("B7","=B3",money,t["objective"])
            sheet.write_formula("B8",'=IF(ABS(SUM(C2:C4)-1)<0.000001,SUM(D2:D4),NA())',money,t["subjective"])
            sheet.write("C7",t["objective_weight"],percent)
            sheet.write_formula("C8","=1-C7",percent,1-t["objective_weight"])
            sheet.write_formula("B9","=SUMPRODUCT(B7:B8,C7:C8)",money,t["combined"])
            sheet.write_formula("B10","=B9/Resumen!B7-1",percent,t["combined_upside"])
            sheet.write_row(11,0,["Factor","Sesgo","Evidencia"],header)
            for i,d in enumerate(t["drivers"],12):
                sheet.write_row(i,0,[d["title"],d["score"],d["reason"]])
            sheet = book.add_worksheet("Macro")
            sheet.set_column(0,6,24)
            sheet.write_row(0,0,["Indicador","Dato","Variación en pb","Fecha","Disponible","Base temporal","Anterior"],header)
            for i,r in enumerate(macro["indicators"],1):
                sheet.write_row(i,0,[r["label"],r["value"],r["move_bp"],r["date"],r["vintage"],r["basis"],r["prior_date"]])
                sheet.write(i,1,r["value"],percent)
            curve = macro["curve"] or {}
            sheet.write_row(6,0,["Curva","Fecha","2 años","10 años","Pendiente en pb","Cambio 30d en pb"],header)
            sheet.write_row(7,0,[curve.get(k) for k in ("code","date","two_year","ten_year","slope_bp","move_bp")])
            sheet.write_row(9,0,["Sensibilidad","Tasa","Valor"],header)
            for i,(label,rate,key) in enumerate([("Base",t["rate"],"objective"),("Curva local",t["anchor_rate"],"anchor_price"),
                    ("+100 pb",t["rate"]+.01,"stress_price"),("-100 pb",t["rate"]-.01,"relief_price")],10):
                sheet.write(i,0,label)
                sheet.write(i,1,rate,percent)
                sheet.write(i,2,t[key],money)
            for i,line in enumerate(macro["missing"]+t["readout"]+t["risks"],15):
                sheet.write(i,0,line)
        assumptions = book.add_worksheet("Supuestos")
        assumptions.set_column(0,1,34)
        assumptions.write_row(0,0,["Supuesto archivado","Valor de la captura"],header)
        for i,(k,v) in enumerate(valuation.get("assumptions",{}).items(),1):
            assumptions.write(i,0,k)
            style = (percent if k in {"discount_rate","terminal_growth","growth","operating_margin","tax_rate",
                                      "net_reinvestment_ratio","payout","terminal_roe"}
                     else whole if k in {"working_capital_change","net_debt","shares"}
                     else money if k == "comparison_price" else None)
            assumptions.write(i,1,json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else v,style)
        if dcf:
            _write_dcf(book, snapshot, header, percent)
        _write_balance(book, snapshot["annual"], header)
        if snapshot.get("financial_hub"):
            _write_financial_hub(book, snapshot["financial_hub"], header)
    return output.getvalue()


def _write_financial_hub(book, hub, header):
    sheet = book.add_worksheet("Financial Hub Pro")
    sheet.set_column(0, 0, 30)
    sheet.set_column(1, 7, 24)
    sheet.freeze_panes(1, 0)
    sheet.write_row(0, 0, ["Consulta", "Enlace"], header)
    row = 1
    for label, url in hub["links"]:
        sheet.write(row, 0, label)
        sheet.write_url(row, 1, url, string="Abrir en Financial Hub")
        row += 1
    sheet.write(row, 0, STATUS_LABELS[hub["status"]])
    row += 1
    if hub.get("link_note"):
        sheet.write(row, 0, hub["link_note"])
        row += 1
    if hub.get("issue"):
        sheet.write(row, 0, hub["issue"])
        row += 1
    if hub.get("observed_at"):
        sheet.write_row(row, 0, ["Fecha de observación", hub["observed_at"]])
        row += 1

    date_format = book.add_format({"num_format": "yyyy-mm-dd"})
    for section in [*hub.get("tables", []), *hub.get("charts", [])]:
        row += 2
        sheet.write(row, 0, section["title"], header)
        sheet.write_url(row, 1, section["source"], string="Abrir fuente")
        row += 1
        if "rows" in section:
            sheet.write_row(row, 0, section["columns"], header)
            for values in section["rows"]:
                row += 1
                sheet.write_row(row, 0, values)
        elif "png_base64" in section:
            sheet.write(row, 0, section["credit"])
            dpi_x, dpi_y = section["dpi"]
            scale = min(1, 580 / section["width"], 260 / section["height"])
            sheet.insert_image(row + 1, 0, "grafico.png", {
                "image_data": BytesIO(b64decode(section["png_base64"])),
                "x_scale": scale * dpi_x / 96, "y_scale": scale * dpi_y / 96,
                "description": section["title"],
            })
            row += 14
        else:
            sheet.write_row(row, 0, ["Fecha", section["unit"]], header)
            start = row + 1
            for day, value in section["points"]:
                row += 1
                sheet.write_datetime(row, 0, date.fromisoformat(day), date_format)
                sheet.write_number(row, 1, value)
            chart = book.add_chart({"type": "line"})
            chart.add_series({
                "categories": [sheet.name, start, 0, row, 0],
                "values": [sheet.name, start, 1, row, 1],
                "line": {"color": "#127367"},
            })
            chart.set_title({"name": section["title"]})
            chart.set_legend({"none": True})
            chart.set_x_axis({"date_axis": True, "num_format": "mmm yyyy"})
            chart.set_y_axis({"name": section["unit"]})
            chart.set_size({"width": 580, "height": 260})
            sheet.insert_chart(start, 3, chart)
            row = max(row, start + 13)


def _comparison_price(snapshot: dict) -> float | None:
    """Recover a same-currency comparison price from an older snapshot when available."""
    model = snapshot["valuation"]["assumptions"]
    if model.get("comparison_price") is not None:
        return model["comparison_price"]
    if snapshot["quote"]["currency"] == snapshot["reporting_currency"]:
        return float(snapshot["quote"]["price"])
    return None


def _write_dcf(book, snapshot: dict, header, percent) -> None:
    """Write the editable base-case bridge in the reporting currency with cached Python outputs."""
    valuation = snapshot["valuation"]
    model = valuation["assumptions"]
    base = valuation["scenarios"]["BASE"]
    actual = snapshot["annual"][0]["values"]
    projections = valuation["projections"]
    comparable = _comparison_price(snapshot)
    sheet = book.add_worksheet("DCF")
    number = book.add_format({"num_format":"#,##0.00"})
    sheet.set_column("A:A", 31)
    sheet.set_column("B:C", 23)
    sheet.set_column("D:D", 31)
    sheet.set_column("E:E", 23)
    sheet.write_row("A1", ["Escenario base", snapshot["reporting_currency"]], header)
    for row, (label, value, style) in enumerate([
        ("Ingresos del ejercicio", actual["revenue"], number), ("Crecimiento", model["growth"], percent),
        ("Margen operativo", model["operating_margin"], percent), ("Tasa fiscal", model["tax_rate"], percent),
        ("Reinversión / ingresos", model["net_reinvestment_ratio"], percent),
        ("Tasa de descuento", model["discount_rate"], percent), ("Crecimiento terminal", model["terminal_growth"], percent),
        ("Deuda neta", model["net_debt"], number), ("Acciones", model["shares"], number),
        ("Precio comparable", comparable, number),
    ], 1):
        sheet.write(row, 3, label)
        sheet.write(row, 4, value, style)
    start = 15
    last = start + len(projections) - 1
    sheet.set_column("J:J",31)
    sheet.set_column("K:K",24)
    sheet.write("J2","Margen terminal")
    sheet.write("K2",model.get("terminal_margin",model["operating_margin"]),percent)
    sheet.write("J3","ROIC incremental / terminal")
    if model.get("terminal_roic_basis")=="ASSUMED_EQUAL_TO_DISCOUNT_RATE":
        sheet.write_formula("K3","=E7",percent,model["discount_rate"])
    else:
        sheet.write("K3",model.get("terminal_roic") or model["discount_rate"],percent)
    sheet.write("J4","Horizonte")
    sheet.write("K4",len(projections))
    sheet.write("J5","Minoritarios / preferentes")
    sheet.write("K5",model.get("non_common_claims",0),number)
    financed = "reinvestment_ratio" in projections[0]
    terminal_investment = 'MAX(E6,MAX(E8,0)*MAX(K2*(1-E5),0)/K3)' if financed or model.get("terminal_roic") is not None else 'E6'
    plan = model.get("forecast_plan")
    if plan:
        terminal_investment = 'MAX(E8,0)*MAX(K2*(1-E5),0)/K3'
    terminal_formula = (f'=IF(AND(COUNT(E5:E8)=4,K3>0,E7>=E8+0.01),B{last}*(1+E8)*'
                        f'(K2*(1-E5)-{terminal_investment})/(E7-E8)/(1+E7)^K4,"N/D")')
    for row, label, formula, cached, style in (
        (3,"VP de flujos explícitos",f'=IF(COUNT(D{start}:D{last})={len(projections)},SUM(D{start}:D{last}),"N/D")',
         sum(p["present_value"] for p in projections),number),
        (4,"VP terminal",terminal_formula,
         base["terminal_pv"],number),
        (5,"Valor empresa",'=IF(COUNT(B3:B4)=2,B3+B4,"N/D")',base["ev"],number),
        (6,"Deuda neta",'=IF(ISNUMBER(E9),E9,"N/D")',model["net_debt"],number),
        (7,"Valor patrimonio",'=IF(COUNT(B5:B6)=2,B5-B6-K5,"N/D")',base["equity"],number),
        (9,"Valor por acción",'=IF(AND(ISNUMBER(B7),E10>0),B7/E10,"N/D")',base["price"],number),
        (10,"Potencial",'=IF(AND(ISNUMBER(B9),E11>0),B9/E11-1,"N/D")',
         valuation["upside"] if comparable is not None else "N/D",percent),
    ):
        sheet.write(f"A{row}",label)
        sheet.write_formula(f"B{row}",formula,style,cached)
    sheet.write_row(f"A{start-1}",["Año","Ingresos","FCFF","Valor presente","Crecimiento","Margen","Reinversión / ventas"],header)
    if plan:
        sheet.write_row(f"H{start-1}",["Ajuste crecimiento","Ajuste margen","Inversión neta / ventas","Crecimiento financiado por presupuesto"],header)
    for row, item in enumerate(projections, start):
        sheet.write(f"A{row}",item["year"])
        growth_adjust = f"+H{row}" if plan else ""
        margin_adjust = f"+I{row}" if plan else ""
        sheet.write_formula(f"E{row}",f'=$E$3+($E$8-$E$3)*(A{row}-1)/($K$4-1){growth_adjust}',percent,item.get("growth",model["growth"]))
        sheet.write_formula(f"F{row}",f'=$E$4+($K$2-$E$4)*(A{row}-1)/($K$4-1){margin_adjust}',percent,item.get("operating_margin",model["operating_margin"]))
        reinvest_formula = f'=MAX($E$6,MAX(E{row},0)*MAX(F{row}*(1-$E$5),0)/$K$3)' if financed else '=$E$6'
        if plan:
            step = plan[row-start]
            sheet.write_row(f"H{row}",[step[k] for k in ("growth_adjustment","margin_adjustment","investment_floor","budget_growth")],percent)
            reinvest_formula = (f'=IF(ISNUMBER(K{row}),J{row}+MAX(E{row}-K{row},0)*MAX(F{row}*(1-$E$5),0)/$K$3,'
                                f'MAX(J{row},MAX(E{row},0)*MAX(F{row}*(1-$E$5),0)/$K$3))')
        sheet.write_formula(f"G{row}",reinvest_formula,percent,item.get("reinvestment_ratio",model["net_reinvestment_ratio"]))
        previous = '$E$2' if row==start else f'B{row-1}'
        sheet.write_formula(f"B{row}",f'={previous}*(1+E{row})',number,item["revenue"])
        sheet.write_formula(f"C{row}",f'=B{row}*(F{row}*(1-$E$5)-G{row})',
                            number,item["fcff"])
        sheet.write_formula(f"D{row}",f'=IF(AND(ISNUMBER(C{row}),ISNUMBER($E$7),$E$7>-1),C{row}/(1+$E$7)^A{row},"N/D")',
                            number,item["present_value"])
    sheet.freeze_panes(start-1, 0)


def _write_balance(book, rows: list[dict], header) -> None:
    """Expose the exact residual and the relative tolerance used for each balance."""
    sheet = book.add_worksheet("Balance")
    sheet.set_column("A:A", 14)
    sheet.set_column("B:E", 19, book.add_format({"num_format":"#,##0"}))
    sheet.set_column("F:F", 16)
    sheet.write_row("A1", ["Cierre fiscal","Activos","Pasivos","Patrimonio","Diferencia","Control"], header)
    sheet.freeze_panes(1, 0)
    for row, period in enumerate(rows, 2):
        values = period["values"]
        entries = [values.get(key) for key in ("assets", "liabilities", "equity")]
        sheet.write_row(f"A{row}",[period["period_end"], *entries])
        residual = entries[0] - entries[1] - entries[2] if None not in entries else "N/D"
        sheet.write_formula(f"E{row}",f'=IF(COUNT(B{row}:D{row})=3,B{row}-C{row}-D{row},"N/D")',None,residual)
        sheet.write_formula(f"F{row}",f'=IF(ISNUMBER(E{row}),IF(ABS(E{row})<=MAX(1,ABS(B{row}),ABS(C{row}+D{row}))*0.001,"PASS","CONFLICT"),"MISSING")',
                            None,period["balance"])
