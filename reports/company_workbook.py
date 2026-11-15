"""Editable institutional-style workbook. Formulas have independently testable caches.

DCF/scenario maths reference input cells; quotes, Monte Carlo and bot opinion
remain dated snapshots and must be regenerated after edits. No IFERROR(...,0)
turns an absent observation into a reassuring financial signal.
"""
from io import BytesIO
import json
import math
import xlsxwriter
from xlsxwriter.utility import xl_col_to_name as col
from valuation.models import DCFAssumptions, Scenario, apply_scenario
from valuation.input_loader import context_from_payload
from valuation.engine import value_model
from dataclasses import replace


def build_company_workbook(result: dict) -> bytes:
    buffer = BytesIO()
    wb = xlsxwriter.Workbook(buffer, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    wb.set_properties({"title": "Finding Alphas | "+result["ticker"], "comments": "Recalculable DCF; dated market, Monte Carlo and LLM snapshots."})
    wb.set_calc_mode("auto")
    fmt = {
        "title": wb.add_format({"bold": True, "font_size": 23, "font_color": "#FFFFFF", "bg_color": "#132840", "valign": "vcenter"}),
        "sub": wb.add_format({"font_color": "#52647A", "text_wrap": True, "font_size": 10}),
        "head": wb.add_format({"bold": True, "bg_color": "#163F4C", "font_color": "white", "text_wrap": True}),
        "label": wb.add_format({"font_color": "#193149", "text_wrap": True, "valign": "top"}),
        "text": wb.add_format({"text_wrap": True, "valign": "top", "font_size": 10}),
        "input": wb.add_format({"bg_color": "#FFF2CC", "font_color": "#164BC5", "num_format": "#,##0.00;[Red](#,##0.00)", "border": 1, "border_color": "#DEE5EC"}),
        "input_pct": wb.add_format({"bg_color": "#FFF2CC", "font_color": "#164BC5", "num_format": "0.00%", "border": 1, "border_color": "#DEE5EC"}),
        "num": wb.add_format({"bg_color": "#F1F5F8", "num_format": "#,##0.00;[Red](#,##0.00)", "font_color": "#193149"}),
        "pct": wb.add_format({"bg_color": "#F1F5F8", "num_format": "0.00%", "font_color": "#193149"}),
        "kpi": wb.add_format({"font_size": 23, "bold": True, "font_color": "#0C8168", "num_format": "#,##0.00"}),
        "warn": wb.add_format({"bg_color": "#FFF2CC", "font_color": "#8A4F0A", "text_wrap": True}),
        "bad": wb.add_format({"bg_color": "#FCE7EA", "font_color": "#9C2937"}),
        "good": wb.add_format({"bg_color": "#E3F5ED", "font_color": "#14765C"}),
    }
    sheets = {}
    def sheet(name, title, subtitle=""):
        s = wb.add_worksheet(name)
        sheets[name] = s
        s.hide_gridlines(2)
        s.set_tab_color("#158769")
        s.set_column("A:A", 43)
        s.set_column("B:B", 25)
        s.set_column("C:C", 3)
        s.set_column("D:Q", 18)
        s.merge_range("A1:L2", title, fmt["title"])
        s.merge_range("A3:L4", subtitle, fmt["sub"])
        s.freeze_panes(6, 3)
        s.set_landscape()
        s.fit_to_pages(1, 0)
        s.repeat_rows(0, 5)
        s.set_footer("&LFinding Alphas&C&A&R&P / &N")
        s.set_paper(9)
        s.set_zoom(90)
        return s
    def write(s, row, column, value, style="text"):
        if value is None:
            s.write_string(row, column, "NO DISPONIBLE", fmt["sub"])
        elif isinstance(value, (dict, list, tuple)):
            s.write_string(row, column, json.dumps(value, ensure_ascii=False, default=str)[:32000], fmt[style])
        else:
            s.write(row, column, value, fmt[style])
    def formula(s, cell, expression, value, style="num"):
        if value is None or isinstance(value, float) and not math.isfinite(value):
            value = "NO DISPONIBLE"
        # An unavailable/invalid combination stays text; no false zero and no
        # formula-error cells in a downloadable report. Arithmetic errors in
        # otherwise valid combinations remain visible to the export audit.
        expression = expression.replace("NA()", '"NO DISPONIBLE"')
        s.write_formula(cell, expression, fmt[style], value)
    ctx = context_from_payload(result)
    m, cfg = ctx.assumptions, ctx.config
    scale = 1e6 if m.amount_unit == "absolute" else 1.
    l2 = result["layers"].get("2", {}).get("metrics", {})
    cases = l2.get("scenarios", {})
    eligible_dcf = bool(cases)
    if eligible_dcf and any("terminal_fcff" not in case for case in cases.values()):
        raise ValueError("Snapshot de un modelo terminal anterior: reanaliza antes de exportar fórmulas actuales. Los datos/JSON originales se conservan.")
    intro = f"{m.company} | {m.ticker} | {m.currency} | Importes/acciones en millones si origen absoluto; precio sin escalar. Modo: {result['mode']}"
    summary = sheet("00_Resumen", "FINDING ALPHAS / EQUITY RESEARCH", intro)
    inputs = sheet("01_Inputs", "Supuestos editables y convenciones", "Amarillo: inputs. Gris: fórmulas. Tasas en decimales; paridad y unidades explícitas. No se imputan datos ausentes.")
    original_inputs = []
    parameters = {
        7:("Empresa",m.company), 8:("Ticker",m.ticker), 9:("Divisa",m.currency), 10:("Precio observado",m.market_price),
        11:("Acciones diluidas usadas",cases.get("base",{}).get("diluted_shares",m.shares_basic)/scale),
        12:("Ingresos base",m.revenue0/scale),13:("Caja",m.cash/scale),14:("Deuda bruta",m.gross_debt/scale),15:("Leases adicionales (sin duplicar deuda)",m.lease_pv/scale),
        16:("Pensiones no financiadas",max(m.unfunded_pension,0)/scale),17:("Minorías / preferentes",m.minorities/scale),18:("Asociadas / activos no operativos",m.associates/scale),
        19:("PV NOL base · recalculado",l2.get("bridge",{}).get("nol_pv",0)/scale),20:("Rf · misma divisa",m.rf),21:("ERP maduro · manual o documentado",m.erp),
        22:("Beta apalancada observada",m.beta_levered),23:("Kd antes de impuestos",m.kd),24:("Tasa fiscal marginal",m.tax_rate),25:("g terminal",m.g_terminal),
        26:("NWC operativo inicial",m.nwc0/scale),27:("D&A / ventas",m.da_pct_sales),28:("Capex / ventas",m.capex_pct_sales),29:("NWC / ventas",m.nwc_pct_sales),
        30:("Ingresos diferidos iniciales",m.deferred_revenue0/scale),31:("Crecimiento ingresos diferidos",m.deferred_revenue_growth),32:("Capital invertido operativo inicial",m.invested_capital0/scale),
        33:("D/E objetivo usado en beta y WACC",m.target_d_e if m.target_d_e is not None else m.debt_value_market/m.equity_value_market),
        34:("Capitalización E para pesos",m.equity_value_market/scale),35:("Deuda de mercado D para pesos",m.debt_value_market/scale),
        36:("Múltiplo EV/EBITDA de salida",cfg.exit_multiple),37:("Convención de descuento",m.discount.value),38:("Fracción stub",m.stub_fraction),
        39:("SBC ya incluido en EBIT", "NO RESTAR DOS VECES"),40:("Unidad de importes y acciones", "millions" if scale == 1e6 else m.amount_unit),
        42:("Probabilidad bear · asumida",cfg.scenario_probabilities["bear"]),43:("Probabilidad base · asumida",cfg.scenario_probabilities["base"]),44:("Probabilidad bull · asumida",cfg.scenario_probabilities["bull"]),
        46:("Activos financieros no operativos adicionales",m.non_operating_assets/scale),
        47:("Desplazamiento g bull/bear · supuesto",m.scenario_terminal_shift),
        53:("Pérdidas fiscales compensables iniciales",m.nol_balance/scale)}
    parameters[54]=('Prima de riesgo país adicional (una vez)',m.country_risk_premium)
    percent_rows = {20,21,23,24,25,27,28,29,31,42,43,44,47,54}
    ri = l2.get("residual_income", {})
    dividend_model = l2.get("ddm", {})
    if ri:
        parameters.update({48:("Book value por acción · RI",ri["book_value_per_share"]),
                           49:("ROE inicial · RI",ri["roe"]),50:("Payout sostenible · RI",ri["payout"])})
        percent_rows.update({49,50})
    if dividend_model:
        parameters.update({51:("Dividendo anual por acción · DDM",result["snapshot"]["data"].get("fundamentals",{}).get("dividend_per_share")),
                           52:("Crecimiento inicial DDM",dividend_model["stage1_growth"])})
        percent_rows.add(52)
    for row,(label,value) in parameters.items():
        write(inputs,row-1,0,label,"label")
        style = "input_pct" if row in percent_rows else "input"
        write(inputs,row-1,1,value,style)
        if value is not None and row not in (19,39,40):
            original_inputs.append(("01_Inputs",f"B{row}",value))
    formula(inputs,"B45","=SUM(B42:B44)",1.,"pct")
    inputs.data_validation("B42:B44",{"validate":"decimal","criteria":"between","minimum":0,"maximum":1})
    inputs.data_validation("B24",{"validate":"decimal","criteria":"between","minimum":0,"maximum":1})
    inputs.data_validation("B37",{"validate":"list","source":["year_end","mid_year","stub"]})
    for i in range(m.years()):
        letter=col(3+i)
        write(inputs,5,3+i,f"Año {i+1}","head")
        for row, val, pct in ((8,m.pad(m.growth,.03)[i],True),(9,m.pad(m.ebit_margin,.18)[i],True),
                              (10,m.pad(m.da_forecast or [m.da_pct_sales],m.da_pct_sales)[i],True),
                              (11,m.pad(m.capex_forecast or [m.capex_pct_sales],m.capex_pct_sales)[i],True),
                              (12,m.pad(m.nwc_forecast or [m.nwc_pct_sales],m.nwc_pct_sales)[i],True)):
            write(inputs,row-1,3+i,val,"input_pct")
            original_inputs.append(("01_Inputs",f"{letter}{row}",val))
    inputs.write_comment("B19","PV del NOL base; cada escenario tiene su propia compensación de EBIT positivo. Sin límites legales jurisdiccionales adicionales: revisar elegibilidad y caducidad.")
    if eligible_dcf:formula(inputs,"B19","='03_DCF_Base'!B36",l2.get("bridge",{}).get("nol_pv",0)/scale)
    inputs.write_comment("B25","g es explícito. No se obtiene multiplicando reinversión por un ROIC calculado con equity de mercado.")
    capital = sheet("07_Coste_Capital","Coste de capital", "CAPM/Hamada; mercado actual para desapalancar y D/E objetivo coherente para beta y pesos. Rf no sustituye una curva cero.")
    cap = result["layers"]["3"]["metrics"]
    cap_rows = [(7,"Rf","='01_Inputs'!B20",m.rf),(8,"ERP","='01_Inputs'!B21",m.erp),
        (9,"Beta desapalancada","='01_Inputs'!B22/(1+(1-'01_Inputs'!B24)*'01_Inputs'!B35/'01_Inputs'!B34)",cap.get("beta_u")),
        (10,"Beta objetivo","=B9*(1+(1-'01_Inputs'!B24)*'01_Inputs'!B33)",cap.get("beta_l")),
        (11,"Ke","=B7+B10*B8+'01_Inputs'!B54",cap.get("ke")),(12,"Kd pre-tax","='01_Inputs'!B23",m.kd),
        (13,"Kd después de impuestos","=B12*(1-'01_Inputs'!B24)",m.kd*(1-m.tax_rate)),
        (14,"Peso E","=1/(1+'01_Inputs'!B33)",1/(1+parameters[33][1])),(15,"Peso D","=1-B14",parameters[33][1]/(1+parameters[33][1])),
        (16,"WACC","=B11*B14+B13*B15",cap.get("wacc"))]
    for row,label,expr,val in cap_rows:
        write(capital,row-1,0,label,"label"); formula(capital,f"B{row}",expr,val,"pct" if row not in (9,10) else "num")
    capital.merge_range("A19:H21","WACC menor que Kd pre-tax puede ser válido por el escudo fiscal. Una cotización de deuda es preferible a deuda contable para pesos; Kd observado se distingue de un supuesto.",fmt["sub"])
    debt_input=cap.get('cost_of_debt_input',{})
    write(capital,23,0,'Procedencia Kd','label');write(capital,23,1,debt_input.get('mode','Analyst assumption'),'text')
    write(capital,24,0,'Incertidumbre WACC','label');write(capital,24,1,cap.get('uncertainty_status','No statistical calibration'),'text')
    for i,(kind,benchmark) in enumerate(cap.get('capital_benchmarks',{}).items(),27):
        for j,value in enumerate((kind,benchmark.get('status'),benchmark.get('publication_date'),benchmark.get('source'),benchmark.get('limitation'))):
            write(capital,i,j,value,'text')
    write(capital,31,0,'Sensibilidades: snapshot del motor; regenerar tras editar inputs. Sin probabilidades asignadas.','text')
    for j,label in enumerate(('Variable','Shock','WACC','Cambio WACC')):write(capital,32,j,label,'head')
    for i,stress in enumerate(cap.get('sensitivity_scenarios',[]),33):
        for j,value in enumerate((stress['driver'],stress['shock'],stress['wacc'],stress['delta_wacc'])):
            write(capital,i,j,value,'text' if j==0 else 'num' if stress['driver']=='beta_levered' and j==1 else 'pct')
    targets = {}
    case_names = {"base":"03_DCF_Base","bear":"04_DCF_Bear","bull":"05_DCF_Bull"}
    if eligible_dcf:
        for key,name in case_names.items():
            s=sheet(name,f"DCF-FCFF / {key.upper()}","Flujos nominales. EBIT incluye SBC si el reporte lo incluye; no se resta nuevamente. Pérdidas no generan devolución fiscal inmediata por defecto.")
            r=cases[key]
            applied=apply_scenario(m.__class__(**{**m.__dict__,"scenario":Scenario(key)}))
            n=m.years()
            labels={8:"Crecimiento ingresos",9:"Margen EBIT",10:"Ingresos",11:"EBIT",12:"NOPAT",13:"D&A",14:"Capex",15:"NWC operativo",16:"ΔNWC",17:"FCFF",18:"Capital invertido cierre",19:"ROIC (capital al inicio)",20:"Exponente descuento",21:"Factor descuento",22:"PV FCFF"}
            for row,label in labels.items(): write(s,row-1,0,label,"label")
            for i in range(n):
                c,prior=col(i+3),col(i+2)
                write(s,6,i+3,i+1,"head")
                growth=f"'01_Inputs'!{c}8"; margin=f"'01_Inputs'!{c}9"
                if key=="bear": growth=f"MAX({growth}-.03,-.99)"; margin=f"({margin}-.03)"
                if key=="bull": growth=f"({growth}+.03)"; margin=f"({margin}+.02)"
                row_expr={8:"="+growth,9:"="+margin,10:f"=({prior}10)*(1+{c}8)" if i else f"='01_Inputs'!B12*(1+{c}8)",
                    11:f"={c}10*{c}9",12:f"={c}11-MAX({c}11,0)*'01_Inputs'!$B$24",13:f"={c}10*'01_Inputs'!{c}10",
                    14:f"={c}10*'01_Inputs'!{c}11",15:f"={c}10*'01_Inputs'!{c}12-'01_Inputs'!$B$30*(1+'01_Inputs'!$B$31)^{i+1}",
                    16:f"={c}15-{prior}15" if i else f"={c}15-('01_Inputs'!B26-'01_Inputs'!B30)",
                    17:f"={c}12+{c}13-{c}14-{c}16",18:f"={prior}18+{c}14-{c}13+{c}16" if i else f"='01_Inputs'!B32+{c}14-{c}13+{c}16",
                    19:f"=IF({prior}18>0,{c}12/{prior}18,NA())" if i else f"=IF('01_Inputs'!B32>0,{c}12/'01_Inputs'!B32,NA())",
                    20:f'=IF(\'01_Inputs\'!$B$37="mid_year",\'01_Inputs\'!$B$38+{i}-.5,IF(\'01_Inputs\'!$B$37="stub",\'01_Inputs\'!$B$38+{i},{i+1}))',
                    21:f"=1/(1+$B$25)^{c}20",22:f"={c}17*{c}21"}
                caches={8:applied.pad(applied.growth,.03)[i],9:applied.pad(applied.ebit_margin,.18)[i],10:r["revenue"][i]/scale,11:r["ebit"][i]/scale,
                    12:r["nopat"][i]/scale,13:r["depreciation"][i]/scale,14:r["capex"][i]/scale,15:r["nwc"][i]/scale,16:r["delta_nwc"][i]/scale,
                    17:r["fcff"][i]/scale,18:r["invested_capital"][i]/scale,19:r["roic"][i],20:r["discount_exponents"][i],21:1/(1+cap["wacc"])**r["discount_exponents"][i],22:r["pv_fcff"][i]/scale}
                for row,expr in row_expr.items(): formula(s,f"{c}{row}",expr,caches[row],"pct" if row in (8,9,19) else "num")
                remaining=m.nol_balance
                for prior_ebit in r["ebit"][:i]:remaining-=min(max(prior_ebit,0.),remaining)
                used=min(max(r["ebit"][i],0.),remaining)
                for row,label,expr,value in (
                    (44,"NOL inicial",f"={prior}46" if i else "='01_Inputs'!B53",remaining/scale),
                    (45,"NOL utilizado",f"=MIN(MAX({c}11,0),{c}44)",used/scale),
                    (46,"NOL final",f"=MAX({c}44-{c}45,0)",(remaining-used)/scale),
                    (47,"PV escudo fiscal NOL",f"={c}45*'01_Inputs'!B24*{c}21",r["nol_shields"][i]/scale/(1+cap["wacc"])**r["discount_exponents"][i])):
                    write(s,row-1,0,label,"label");formula(s,f"{c}{row}",expr,value)
            last=col(n+2)
            terminal_time=m.stub_fraction+n-1 if m.discount.value=="stub" else n
            gexpr="='01_Inputs'!B25" if key=="base" else "='01_Inputs'!B25-'01_Inputs'!B47" if key=="bear" else "='01_Inputs'!B25+'01_Inputs'!B47"
            sums=[(25,"WACC","='07_Coste_Capital'!B16",cap["wacc"]),(26,"g terminal",gexpr,applied.g_terminal),
                (27,"Terminal Gordon",f"=IF(B25>B26,B43/(B25-B26),NA())",r["terminal_value"]/scale),
                (28,"PV terminal",f'=B27/(1+B25)^IF(\'01_Inputs\'!B37="stub",\'01_Inputs\'!B38+{n}-1,{n})',r["pv_terminal"]/scale),
                (29,"PV flujos explícitos",f"=SUM(D22:{last}22)",sum(r["pv_fcff"])/scale),(30,"Enterprise value","=B28+B29",r["ev"]/scale),
                (31,"Equity residual","=B30+'01_Inputs'!B13-'01_Inputs'!B14-'01_Inputs'!B15-'01_Inputs'!B16-'01_Inputs'!B17+'01_Inputs'!B18+B36+'01_Inputs'!B46",r["equity_value"]/scale),
                (32,"Acciones diluidas","='01_Inputs'!B11",r["diluted_shares"]/scale),(33,"Precio residual por acción","=B31/B32",r["target_price"]),
                (34,"Upside vs precio","=B33/'01_Inputs'!B10-1",r["target_price"]/m.market_price-1),
                (35,"Dependencia de terminal","=IF(B30>0,B28/B30,NA())",r["terminal_share"]),
                (36,"PV NOL del escenario",f"=SUM(D47:{last}47)",r["nol_pv"]/scale)]
            for row,label,expr,value in sums:
                write(s,row-1,0,label,"label");formula(s,f"B{row}",expr,value,"pct" if row in (25,26,34,35) else "num")
            tc=r["terminal_components"]
            terminal_rows=[(38,"NOPAT n+1",f"={last}12*(1+B26)",tc["nopat"]),
                (39,"D&A n+1",f"={last}13*(1+B26)",tc["depreciation"]),
                (40,"Capex n+1",f"={last}14*(1+B26)",tc["capex"]),
                (41,"ΔNWC n+1",f"={last}15*B26",tc["delta_nwc"]),
                (42,"Reinversión terminal","=B40-B39+B41",tc["reinvestment"]),
                (43,"FCFF n+1 normalizado","=B38-B42",r["terminal_fcff"])]
            for row,label,expr,value in terminal_rows:
                write(s,row-1,0,label,"label");formula(s,f"B{row}",expr,value/scale)
            targets[key]=r["target_price"]
            chart=wb.add_chart({"type":"column"})
            chart.add_series({"name":"FCFF", "categories":[name,6,3,6,n+2],"values":[name,16,3,16,n+2],"fill":{"color":"#169A7A"},"border":{"none":True}})
            chart.set_title({"name":"Flujos de caja explícitos"});chart.set_legend({"none":True});s.insert_chart("D25",chart,{"x_scale":1.25,"y_scale":.85})
    elif not ri:
        s=sheet("03_Modelo_No_Activado","Valoración sin dependencias completas","No se fuerza FCFF en bancos; un dato ausente no equivale a cero.")
        for i, warning in enumerate(result["layers"]["2"].get("warnings",[]),7):
            s.merge_range(i,0,i+1,9,warning,fmt["warn"])
    if ri:
        s=sheet("03_Residual_Income","Residual Income / clean surplus","Valores por acción. ROE converge linealmente a Ke; residual income terminal cero. No se valora un banco con FCFF industrial.")
        rows=ri["projection"]; n_ri=len(rows)
        labels={8:"Book value inicial",9:"ROE proyectado",10:"Beneficio neto",11:"Dividendo",12:"Book value final",13:"Coste de equity",14:"Residual income",15:"Factor descuento",16:"PV residual income"}
        for row,label in labels.items():write(s,row-1,0,label,"label")
        for i,record in enumerate(rows):
            c,previous=col(i+3),col(i+2); year=i+1
            write(s,6,i+3,year,"head")
            exprs={8:"='01_Inputs'!B48" if i==0 else f"={previous}12",
                   9:f"='01_Inputs'!B49+('07_Coste_Capital'!B11-'01_Inputs'!B49)*{i}/{n_ri-1}",
                   10:f"={c}8*{c}9",11:f"=MAX({c}10,0)*'01_Inputs'!B50",12:f"={c}8+{c}10-{c}11",
                   13:"='07_Coste_Capital'!B11",14:f"={c}10-{c}13*{c}8",15:f"=1/(1+{c}13)^{year}",16:f"={c}14*{c}15"}
            keys={8:"book_start",9:"roe",10:"net_income",11:"dividends",12:"book_end",13:None,14:"residual_income",15:"discount_factor",16:"pv_residual_income"}
            for row,expr in exprs.items():formula(s,f"{c}{row}",expr,ri["ke"] if row==13 else record[keys[row]],"pct" if row in (9,13) else "num")
        write(s,18,0,"Book value actual por acción","label");formula(s,"B19","='01_Inputs'!B48",ri["book_value_per_share"])
        write(s,19,0,"PV residual income","label");formula(s,"B20",f"=SUM(D16:{col(n_ri+2)}16)",sum(x["pv_residual_income"] for x in rows))
        write(s,20,0,"Valor estimado por acción","label");formula(s,"B21","=B19+B20",ri["target_price"],"kpi")
        write(s,21,0,"Upside condicionado a supuestos","label");formula(s,"B22","=B21/'01_Inputs'!B10-1",ri["target_price"]/m.market_price-1,"pct")
    if dividend_model:
        s=sheet("18_Dividendos","DDM multi-etapa","5 años iniciales, 5 años de transición lineal y terminal Gordon a Ke. Flujos por acción; no se suman al DCF o RI.")
        dividends=dividend_model["dividends"]
        for row,label in ((8,"Crecimiento dividendo"),(9,"Dividendo"),(10,"PV dividendo")) :write(s,row-1,0,label,"label")
        for i,dividend in enumerate(dividends):
            c,previous=col(i+3),col(i+2);write(s,6,i+3,i+1,"head")
            growth="='01_Inputs'!B52" if i<5 else f"='01_Inputs'!B52+('01_Inputs'!B25-'01_Inputs'!B52)*{i-4}/5"
            rate=dividend_model["stage1_growth"] if i<5 else dividend_model["stage1_growth"]+(dividend_model["terminal_growth"]-dividend_model["stage1_growth"])*(i-4)/5
            formula(s,f"{c}8",growth,rate,"pct")
            formula(s,f"{c}9",f"={previous}9*(1+{c}8)" if i else f"='01_Inputs'!B51*(1+{c}8)",dividend)
            formula(s,f"{c}10",f"={c}9/(1+'07_Coste_Capital'!B11)^{i+1}",dividend/(1+dividend_model["ke"])**(i+1))
        terminal=dividends[-1]*(1+dividend_model["terminal_growth"])/(dividend_model["ke"]-dividend_model["terminal_growth"])/(1+dividend_model["ke"])**10
        write(s,12,0,"PV terminal","label");formula(s,"B13","=IF('07_Coste_Capital'!B11>'01_Inputs'!B25,M9*(1+'01_Inputs'!B25)/('07_Coste_Capital'!B11-'01_Inputs'!B25)/(1+'07_Coste_Capital'!B11)^10,NA())",terminal)
        write(s,13,0,"Valor DDM por acción","label");formula(s,"B14","=SUM(D10:M10)+B13",dividend_model["target_price"],"kpi")
    bridge=sheet("06_Terminal_Puente","Terminal y puente a accionistas","Gordon y múltiplo de salida se muestran separados. No se promedian por conveniencia ni se descuenta un terminal a cierre como flujo de mitad de año.")
    if eligible_dcf:
        for i,key in enumerate(("bear","base","bull")):
            c=col(i+3); name=case_names[key]; r=cases[key]; last=col(m.years()+2)
            write(bridge,5,i+3,key.upper(),"head")
            for row,label,expr,val in [(8,"EV Gordon",f"='{name}'!B30",r["ev"]/scale),(9,"Equity Gordon",f"='{name}'!B31",r["equity_value"]/scale),
                (10,"Precio Gordon",f"='{name}'!B33",r["target_price"]),
                (12,"Terminal por múltiplo",f"=IF(ISNUMBER('01_Inputs'!B36),('{name}'!{last}11+'{name}'!{last}13)*'01_Inputs'!B36,NA())",None if cfg.exit_multiple is None else (r["ebit"][-1]+r["depreciation"][-1])*cfg.exit_multiple/scale),
                (13,"EV salida",f"=IF(ISNUMBER({c}12),'{name}'!B29+{c}12/(1+'{name}'!B25)^IF('01_Inputs'!B37=\"stub\",'01_Inputs'!B38+{m.years()}-1,{m.years()}),NA())",None if r["exit_target_price"] is None else r["ev"]/scale+(r["exit_target_price"]-r["target_price"])*r["diluted_shares"]/scale),
                (14,"Precio salida",f"=IF(ISNUMBER({c}13),({c}13-'{name}'!B30+'{name}'!B31)/'01_Inputs'!B11,NA())",r["exit_target_price"])]:
                write(bridge,row-1,0,label,"label");formula(bridge,f"{c}{row}",expr,val)
    historical=sheet("02_Historicos","Estados financieros históricos","Periodos homogéneos; valores ausentes permanecen no disponibles. Yahoo es vintage actual; SEC conserva filed/accn en la hoja de fuentes.")
    statement_fields=["revenue","ebit","net_income","gross_profit","operating_cashflow","capex","depreciation","sbc","assets","liabilities","equity","cash","debt","current_assets","current_liabilities","long_term_debt","receivables","ppe","retained_earnings","interest","sga","basic_shares","diluted_shares","common_equity","common_net_income","short_term_investments","long_term_investments","income_tax","pretax_income","dividends_paid","dividend_per_share"]
    statements=result["snapshot"]["data"].get("statements",[])
    for j,record in enumerate(statements[:15]):
        write(historical,5,j+3,f'{record["period"]} | {record.get("currency",m.currency)}',"head")
        for i,key in enumerate(statement_fields,7):
            write(historical,i-1,0,key,"label")
            val=record["values"].get(key,{}).get("value")
            write(historical,i-1,j+3,None if val is None else val if key=="dividend_per_share" else val/scale,"num")
    lineage_start=len(statement_fields)+10
    lineage_headers=["Periodo","Campo","Valor de origen","Divisa","Unidad","Fuente","Código origen","Fecha recuperación"]
    for j,label in enumerate(lineage_headers):write(historical,lineage_start,j,label,"head")
    lr=lineage_start+1
    for record in statements[:15]:
        for key,detail in record.get("values",{}).items():
            for j,val in enumerate((record.get("period"),key,detail.get("value"),detail.get("currency",record.get("currency",m.currency)),detail.get("unit","money"),detail.get("source"),detail.get("raw_code"),detail.get("retrieved_at"))):write(historical,lr,j,val,"num" if isinstance(val,(int,float)) else "text")
            lr+=1
    quality=sheet("10_Calidad","Calidad de beneficio y riesgo de value trap","Métricas de screening, no prueba de fraude ni predicción de quiebra. Activos de cierre y denominadores no positivos requieren interpretación específica.")
    diagnostic=result.get("diagnostics",{})
    for i,(key,val) in enumerate(diagnostic.get("metrics",{}).items(),7):
        write(quality,i-1,0,key,"label");write(quality,i-1,1,val,"num" if isinstance(val,(float,int)) else "text")
    offset=max(len(diagnostic.get("metrics",{}))+9,12)
    for i,text in enumerate(diagnostic.get("missing",[])+diagnostic.get("notes",[])):
        row=offset+i*3
        quality.merge_range(row,0,row+1,7,text,fmt["warn"])
    stresses=sheet("08_Escenarios12","Doce escenarios de estrés por conductores","No son doce probabilidades de mercado. Se recalculan crecimiento, margen, WACC y g; difieren económicamente entre sí.")
    headers=["Escenario","Δ crecimiento","Δ margen","Δ WACC","Δ g","Precio","Upside","Estado"]
    for c,h in enumerate(headers):write(stresses,5,c,h,"head")
    base=l2.get("scenarios",{}).get("base",{})
    for i,stress in enumerate(result.get("stress_scenarios",[]),7):
        values=[stress["name"],stress["growth_shift"],stress["margin_shift"],stress["wacc_shift"],stress["terminal_growth_shift"],stress.get("target_price"),stress.get("upside"),stress["status"]]
        for j,val in enumerate(values):write(stresses,i-1,j,val,"pct" if j in (1,2,3,4,6) else "num" if j==5 else "text")
        if eligible_dcf and stress["status"]=="OK":
            projected=value_model(replace(m,scenario=Scenario.BASE,wacc_override=cap["wacc"]+stress["wacc_shift"],
                growth=[g+stress["growth_shift"] for g in m.pad(m.growth,.03)],
                ebit_margin=[v+stress["margin_shift"] for v in m.pad(m.ebit_margin,.18)],g_terminal=m.g_terminal+stress["terminal_growth_shift"]))
            start=27+(i-7)*13
            stresses.merge_range(start,0,start,2,stress["name"],fmt["head"])
            for j in range(m.years()):
                c,previous=col(j+3),col(j+2)
                # Per-driver forecast, not a uniform multiplier on existing FCFF.
                rows={1:("Ingresos",f"=({previous}{start+2})*(1+'01_Inputs'!{c}8+$B${i})" if j else f"='01_Inputs'!B12*(1+'01_Inputs'!{c}8+$B${i})",projected.revenue[j]/scale),
                    2:("EBIT",f"={c}{start+2}*('01_Inputs'!{c}9+$C${i})",projected.ebit[j]/scale),
                    3:("NOPAT",f"={c}{start+3}-MAX({c}{start+3},0)*'01_Inputs'!B24",projected.nopat[j]/scale),
                    4:("D&A",f"={c}{start+2}*'01_Inputs'!{c}10",projected.da[j]/scale),
                    5:("Capex",f"={c}{start+2}*'01_Inputs'!{c}11",projected.capex[j]/scale),
                    6:("NWC",f"={c}{start+2}*'01_Inputs'!{c}12-'01_Inputs'!B30*(1+'01_Inputs'!B31)^{j+1}",projected.nwc[j]/scale),
                    7:("ΔNWC",f"={c}{start+7}-{previous}{start+7}" if j else f"={c}{start+7}-('01_Inputs'!B26-'01_Inputs'!B30)",projected.delta_nwc[j]/scale),
                    8:("FCFF",f"={c}{start+4}+{c}{start+5}-{c}{start+6}-{c}{start+8}",projected.fcff[j]/scale),
                    9:("PV FCFF",f"={c}{start+9}/(1+'07_Coste_Capital'!B16+$D${i})^'03_DCF_Base'!{c}20",projected.pv_fcff[j]/scale)}
                for offset,(label,expr,value) in rows.items():
                    write(stresses,start+offset,0,label,"label");formula(stresses,f"{c}{start+offset+1}",expr,value)
                remaining=m.nol_balance
                for prior_ebit in projected.ebit[:j]:remaining-=min(max(prior_ebit,0.),remaining)
                used=min(max(projected.ebit[j],0.),remaining)
                prior_nol=f"{previous}{start+11}" if j else "'01_Inputs'!B53"
                write(stresses,start+10,0,"NOL final","label")
                formula(stresses,f"{c}{start+11}",f"=MAX({prior_nol}-MIN(MAX({c}{start+3},0),{prior_nol}),0)",(remaining-used)/scale)
                write(stresses,start+11,0,"PV escudo NOL","label")
                formula(stresses,f"{c}{start+12}",f"=MIN(MAX({c}{start+3},0),{prior_nol})*'01_Inputs'!B24/(1+'07_Coste_Capital'!B16+$D${i})^'03_DCF_Base'!{c}20",projected.nol_shields[j]/scale/(1+projected.wacc)**projected.discount_exponents[j])
            last=col(m.years()+2)
            w=f"('07_Coste_Capital'!B16+$D{i})";g=f"('01_Inputs'!B25+$E{i})"
            terminal_flow=f"(({last}{start+4}+{last}{start+5}-{last}{start+6})*(1+{g})-{last}{start+7}*{g})"
            tv=f"{terminal_flow}/({w}-{g})/(1+{w})^IF('01_Inputs'!B37=\"stub\",'01_Inputs'!B38+{m.years()}-1,{m.years()})"
            expr=f"=IF({w}<={g},NA(),(SUM(D{start+10}:{last}{start+10})+{tv}+'03_DCF_Base'!B31-'03_DCF_Base'!B30-'03_DCF_Base'!B36+SUM(D{start+12}:{last}{start+12}))/'01_Inputs'!B11)"
            formula(stresses,f"F{i}",expr,stress["target_price"])
            formula(stresses,f"G{i}",f"=F{i}/'01_Inputs'!B10-1",stress["upside"],"pct")
    sensitivity=sheet("09_Sensibilidad","Mapa WACC × crecimiento terminal","Flujos del caso base; bridge financiero constante y NOL redescontado al WACC de cada celda. Combinaciones WACC ≤ g son inválidas; nunca equivalen a precio cero.")
    sens=l2.get("sensitivity",{})
    if eligible_dcf:
        for j,g in enumerate(sens["growth"],3):write(sensitivity,5,j,g,"input_pct")
        for i,wacc in enumerate(sens["wacc"],7):
            write(sensitivity,i-1,1,wacc,"input_pct")
            for j,g in enumerate(sens["growth"],3):
                c=col(j);name=case_names["base"];last=col(m.years()+2)
                terms="+".join(f"'{name}'!{col(k+3)}17/(1+$B{i})^'{name}'!{col(k+3)}20" for k in range(m.years()))
                terminal_flow=f"(('{name}'!{last}12+'{name}'!{last}13-'{name}'!{last}14)*(1+{c}$6)-'{name}'!{last}15*{c}$6)"
                terminal=f"{terminal_flow}/($B{i}-{c}$6)/(1+$B{i})^IF('01_Inputs'!B37=\"stub\",'01_Inputs'!B38+{m.years()}-1,{m.years()})"
                nol_terms="+".join(f"'{name}'!{col(k+3)}45*'01_Inputs'!B24/(1+$B{i})^'{name}'!{col(k+3)}20" for k in range(m.years()))
                expr=f"=IF($B{i}<={c}$6,NA(),({terms}+{terminal}+'{name}'!B31-'{name}'!B30-'{name}'!B36+{nol_terms})/'01_Inputs'!B11)"
                formula(sensitivity,f"{c}{i}",expr,sens["prices"][i-7][j-3])
        sensitivity.conditional_format(6,3,5+len(sens["wacc"]),2+len(sens["growth"]),{"type":"3_color_scale"})
    def records_sheet(name,title,records,columns,description):
        s=sheet(name,title,description)
        for j,key in enumerate(columns):write(s,5,j,key,"head")
        for i,record in enumerate(records,6):
            s.set_row(i,42)
            for j,key in enumerate(columns):write(s,i,j,record.get(key),"num" if isinstance(record.get(key),(float,int)) else "text")
        if records:s.autofilter(5,0,5+len(records),len(columns)-1)
        return s
    records_sheet("11_Comparables","Valoración relativa",result["layers"].get("1",{}).get("metrics",{}).get("valuations",[]),["multiple","n","p25","median","p75","price_low","target_price","price_high"],"Universo y magnitudes trazables. Comparables insuficientes no se convierten en una mediana ficticia.")
    mc=result["layers"].get("4",{}).get("metrics",{})
    records_sheet("12_Riesgo_MC","Monte Carlo y estabilidad",[{"metric":k,"value":v} for k,v in mc.items() if k in ("percentiles","mean","std","fragility","rejected_fraction","numerical_checkpoints","uncertainties","correlation")],["metric","value"],"Snapshot de incertidumbres asumidas. Convergencia numérica no es precisión predictiva. Regenerar tras modificar inputs.")
    audit_rows=result["nodes"]+[dict(node=c["check"],status=c["status"],message=c["detail"]) for c in result.get("checkpoints",[])]
    records_sheet("13_Nodos","Validación cruzada y cascada matemática",audit_rows,["node","status","message","magnitude","affected_layers","metrics"],"PASS / WARNING / FAIL / SKIPPED / UNMEASURED. V01–V10 y recálculos independientes; sin datos no se certifica un cálculo.")
    opinion=sheet("14_Opinion_Bot","Revisión subjetiva del bot","Texto generado fuera de las fórmulas; opinión no certificada. No altera el precio matemático. Consultar las evidencias y la identidad del modelo.")
    review=result.get("analyst_review",{})
    write(opinion,5,0,"Estado","head");write(opinion,5,1,review.get("status","NOT_REQUESTED"),"head")
    opinion.merge_range("A8:J9",review.get("qualification",review.get("reason","No se solicitó bot; no hay texto prefabricado como sustituto.")),fmt["warn"])
    rr=11
    for section in review.get("sections",[]):
        opinion.merge_range(rr,0,rr,9,section["title"],fmt["head"])
        opinion.merge_range(rr+1,0,rr+4,9,section["reasoning_summary"],fmt["text"])
        opinion.merge_range(rr+5,0,rr+5,9,"Evidencias: "+", ".join(section["evidence_ids"]),fmt["sub"])
        rr+=8
    for key,fact in review.get("facts",{}).items():
        write(opinion,rr,0,key+" · "+fact["definition"],"label");opinion.merge_range(rr,1,rr+1,9,json.dumps(fact["value"],ensure_ascii=False)[:2000],fmt["text"]);rr+=3
    sources=records_sheet("15_Fuentes","Fuentes y fechas",result.get("sources",[]),["id","status","source","date","retrieved_at","methodology","reason"],"Datos de mercado retrasados o snapshot. No se presenta una fuente fallida como una conexión operativa.")
    comparisons=result.get("source_comparisons",[])+result["snapshot"]["data"].get("quote_comparisons",[])
    records_sheet("16_Reconciliacion","Contraste de fuentes",comparisons,["metric","period","sec","yahoo","financial_hub","relative_gap","status","filed","reason"],"Cuentas: misma moneda y cierre. Cotizaciones: identidad/mercado, moneda y tiempos comparables. Datos no comparables no se declaran PASS.")
    guide=sheet("17_Guia","Cómo revisar el modelo","El Excel contiene fórmulas y resultados cacheados, y permite recalcular los drivers. Las opiniones y fuentes externas son snapshots.")
    guidance=["1. Confirma ticker, moneda, unidad, fecha de precio y cierres de estados.","2. Revisa crecimiento y márgenes anuales en 01_Inputs. Amarillo significa supuesto editable, no dato observado.",
        "3. Revisa Rf, ERP, beta, Kd y estructura objetivo. ERP 2% es un supuesto solicitado, no una promesa de error.","4. Lee Gordon y salida por separado; verifica reinversión y peso del terminal.",
        "5. El precio residual negativo no es cotización negativa ejecutable. El equity de responsabilidad limitada requiere modelo de distress adicional.",
        "6. EBIT reportado incluye SBC: restarlo de nuevo duplicaría el gasto. Dilución actual y coste económico futuro son conceptos distintos.",
        "7. No usar NOPAT como beneficio neto para P/E. No mezclar deuda actual y EBITDA de un año futuro para diagnosticar apalancamiento actual.",
        "8. Ausencia de Beneish/Altman no significa seguridad; los scores tienen ámbitos de aplicabilidad.","9. Tras editar inputs, regenerar MC, bot y validaciones desde la aplicación. El control de cambios avisa en el resumen.",
        "10. Opinión del bot: interpretación subjetiva no certificada, con IDs de evidencia; no sustituye diligencia del analista."]
    for i,text in enumerate(guidance):guide.merge_range(6+i*3,0,8+i*3,9,text,fmt["text"])
    changes=sheet("19_Control_Cambios","Trazabilidad de inputs","Comparación de los inputs actuales con el snapshot. Los datos no recalculables deben regenerarse si hay cambios.")
    for j,h in enumerate(("Celda","Valor actual","Valor original","Estado")):write(changes,5,j,h,"head")
    for i,(name,cell,value) in enumerate(original_inputs,7):
        write(changes,i-1,0,name+"!"+cell)
        formula(changes,f"B{i}",f"='{name}'!{cell}",value)
        write(changes,i-1,2,value)
        formula(changes,f"D{i}",f'=IF(ISNUMBER(C{i}),IF(ABS(B{i}-C{i})<=1E-10*MAX(1,ABS(C{i})),"OK","CHANGED"),IF(B{i}=C{i},"OK","CHANGED"))',"OK","text")
    records_sheet("20_Ensemble","Ensemble original y cobertura",[{"layer":k,"name":v["name"],"status":v["status"],"confidence":v["confidence"],"target":v["target_price"],"weight":result["final"].get("weights",{}).get(k,0)} for k,v in result["layers"].items()],
        ["layer","name","status","confidence","target","weight"],"Snapshot. MC y macro no son votos independientes del DCF por defecto; la opinión no se convierte en un precio sin calibración.")
    for row,label in ((7,"Precio de referencia"),(8,"DCF base Gordon"),(9,"DCF ponderado bear/base/bull"),(10,"Ensemble original · snapshot"),(12,"Estado del snapshot")):
        write(summary,row-1,0,label,"label")
    formula(summary,"B7","='01_Inputs'!B10",m.market_price,"kpi")
    if eligible_dcf:
        formula(summary,"B8","='03_DCF_Base'!B33",targets["base"],"kpi")
        formula(summary,"B9","=IF(ABS('01_Inputs'!B45-1)<0.0000001,'04_DCF_Bear'!B33*'01_Inputs'!B42+'03_DCF_Base'!B33*'01_Inputs'!B43+'05_DCF_Bull'!B33*'01_Inputs'!B44,NA())",l2["scenario_weighted_price"],"kpi")
    elif ri:
        write(summary,7,0,"Residual Income · valor por acción","label")
        formula(summary,"B8","='03_Residual_Income'!B21",ri["target_price"],"kpi")
        write(summary,8,0,"DDM · contraste separado","label")
        if dividend_model:formula(summary,"B9","='18_Dividendos'!B14",dividend_model["target_price"],"kpi")
        else:write(summary,8,1,None)
    write(summary,9,1,result["final"].get("target_price"),"kpi")
    write(summary,12,0,'Estado de investigación','label')
    write(summary,12,1,result.get('research_validation',{}).get('status','PROVISIONAL'),'warn')
    formula(summary,"B12",f'=IF(COUNTIF(\'19_Control_Cambios\'!D7:D{len(original_inputs)+6},"CHANGED")>0,"EDITADO: regenerar MC/bot/nodos","SNAPSHOT ORIGINAL")',"SNAPSHOT ORIGINAL","warn")
    summary.merge_range("A15:J17","Valoración condicionada a supuestos; no es probabilidad de beneficio. Las cotizaciones pueden estar retrasadas. Los controles numéricos no certifican un error predictivo del 2%.",fmt["warn"])
    for i,(name,s) in enumerate(sheets.items(),20):summary.write_url(i,0,f"internal:'{name}'!A1",string=name)
    for s in sheets.values():
        s.print_area(0,0,max(s.dim_rowmax or 20,20),max(s.dim_colmax or 10,10))
    wb.close()
    from reports.export_checks import validate_xlsx
    return validate_xlsx(buffer.getvalue(),["00_Resumen","01_Inputs","13_Nodos","16_Reconciliacion"])
