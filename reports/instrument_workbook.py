"""Editable specialized workbooks, with cached results from the common core.

Structural bond schedule inputs stay fixed; price, coupon, curve and market dirty
price are editable. YTM is solved by transparent bracketing, never a dated XIRR
approximation of a fractional regular-coupon schedule.
"""
from io import BytesIO
import math
import json
from decimal import Decimal

import xlsxwriter
from reports.export_checks import validate_xlsx


def build_instrument_workbook(snapshot):
    stream=BytesIO()
    wb=xlsxwriter.Workbook(stream,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False,"use_future_functions":True})
    wb.set_calc_mode("auto")
    fmt=dict(title=wb.add_format({"bold":True,"font_size":21,"font_color":"white","bg_color":"#17212B"}),
        head=wb.add_format({"bold":True,"font_color":"#FFB347","bg_color":"#17212B","text_wrap":True}),
        text=wb.add_format({"text_wrap":True,"valign":"top"}),
        input=wb.add_format({"bg_color":"#FFF2CC","font_color":"#164BC5","num_format":"0.00000000"}),
        fixed=wb.add_format({"bg_color":"#E7EDF3","num_format":"0.00000000"}),
        num=wb.add_format({"num_format":"#,##0.00000000;[Red](#,##0.00000000)"}),
        pct=wb.add_format({"num_format":"0.0000%"}),
        warning=wb.add_format({"bg_color":"#FFF2CC","font_color":"#865413","text_wrap":True}))
    sheets={}
    def sheet(name,title):
        ws=wb.add_worksheet(name);sheets[name]=ws
        ws.hide_gridlines(2);ws.set_column(0,0,43);ws.set_column(1,1,25);ws.set_column(2,7,24)
        ws.merge_range("A1:H2",title,fmt["title"]);ws.freeze_panes(6,1);ws.set_landscape();ws.fit_to_pages(1,0)
        ws.set_footer("&LFinding Alphas&C"+snapshot["kind"]+"&R&P / &N")
        return ws
    summary=sheet("00_Resumen","FINDING ALPHAS / "+snapshot["kind"].upper())
    inputs=sheet("01_Inputs","Supuestos y unidades")
    inputs.write_row("A5",["Input","Valor editable amarillo","Original capturado"],fmt["head"])
    inputs.set_column(3,3,None,None,{"hidden":True})
    fixed_rows=set()
    i=snapshot["inputs"];r=snapshot["result"];kind=snapshot["kind"]
    def input_row(row,label,value,editable=True,minimum=None,maximum=None):
        inputs.write(row-1,0,label,fmt["text"])
        original="NO DISPONIBLE" if value is None else value
        numeric=float(value) if isinstance(value,(int,float,Decimal)) else original
        inputs.write(row-1,1,numeric,fmt["input"] if editable else fmt["fixed"])
        # Preserve base-10 input strings for financial amounts where Excel only
        # retains 15 significant decimal digits in its floating-point cells.
        inputs.write(row-1,2,str(value) if isinstance(value,Decimal) else original,fmt["fixed"])
        inputs.write(row-1,3,numeric,fmt["fixed"])
        if not editable:fixed_rows.add(row)
        if editable and isinstance(numeric,(int,float)) and minimum is not None:
            inputs.data_validation(row-1,1,row-1,1,{"validate":"decimal","criteria":"between","minimum":minimum,"maximum":maximum if maximum is not None else 1e18,"error_type":"stop","error_title":"Input fuera de rango","error_message":"Revisa unidades y límites del modelo."})
    def formula(ws,cell,expression,cache,style="num",array=False):
        if cache is None or isinstance(cache,float) and not math.isfinite(cache):
            raise ValueError("No se exportan caches financieros no finitos")
        function=ws.write_array_formula if array else ws.write_formula
        function(cell,expression,fmt[style],float(cache) if isinstance(cache,Decimal) else cache)
    summary.write_row("A4",["Moneda",snapshot["currency"],"Generado",snapshot["generated_at"]])
    summary.write_row("A5",["Estado matemático",snapshot["status"],"Fuente","Inputs manuales"])
    if kind=="option":
        params=[("Spot",i["spot"]),("Strike",i["strike"]),("Plazo en años",i["time_years"]),("Volatilidad decimal",i["volatility"]),("Tipo cero anual efectivo",i["zero_rate"]),("Dividend yield continuo",i["dividend_yield"]),("Tipo call/put",i["option_type"]),("Prima observada opcional",i.get("market_price")),("Moneda",i["currency"])]
        for row,(label,value) in enumerate(params,7):input_row(row,label,value)
        for row,low,high in [(7,1e-12,1e12),(8,1e-12,1e12),(9,1e-12,50),(10,1e-12,5),(11,-.499999999,1),(12,0,1)]:
            inputs.data_validation(f"B{row}",{"validate":"decimal","criteria":"between","minimum":low,"maximum":high,"error_type":"stop"})
        inputs.data_validation("B13",{"validate":"list","source":["call","put"],"error_type":"stop"})
        model=sheet("02_Modelo","Opción europea / BSM con curva compartida")
        # S,K,T,sigma,r_eff,q: absolute references make scenario formulas auditable.
        s,k,t,v,re,q=(f"'01_Inputs'!$B${j}" for j in range(7,13))
        sign='IF(\'01_Inputs\'!$B$13="call",1,-1)'
        df=f"(1+{re})^(-{t})";rc=f"LN(1+{re})";dq=f"EXP(-{q}*{t})"
        d1=f"((LN({s}/{k})+({rc}-{q}+{v}^2/2)*{t})/({v}*SQRT({t})))";d2=f"({d1}-{v}*SQRT({t}))"
        cdf=lambda x:f"NORM.S.DIST({x},TRUE)"
        pdf=lambda x:f"NORM.S.DIST({x},FALSE)"
        px=f"{sign}*({s}*{dq}*{cdf(sign+'*'+d1)}-{k}*{df}*{cdf(sign+'*'+d2)})"
        calculations=[("Precio teórico",px,r["price"]),("Delta",f"{sign}*{dq}*{cdf(sign+'*'+d1)}",r["delta"]),
            ("Gamma",f"{dq}*{pdf(d1)}/({s}*{v}*SQRT({t}))",r["gamma"]),
            ("Vega por punto vol",f"{s}*{dq}*{pdf(d1)}*SQRT({t})*.01",r["vega_per_vol_point"]),
            ("Theta por día",f"(-{s}*{dq}*{pdf(d1)}*{v}/(2*SQRT({t}))-{sign}*{rc}*{k}*{df}*{cdf(sign+'*'+d2)}+{sign}*{q}*{s}*{dq}*{cdf(sign+'*'+d1)})/365",r["theta_per_day"]),
            ("Rho por punto efectivo",f"{sign}*{k}*{t}*{df}*{cdf(sign+'*'+d2)}/(1+{re})*.01",r["rho_per_effective_rate_point"]),
            ("Factor descuento",df,r["discount_factor"]),("Tipo continuo equivalente",rc,r["continuous_zero_rate"])]
        for row,(label,expression,value) in enumerate(calculations,7):
            model.write(row-1,0,label);formula(model,f"B{row}","="+expression,value)
            if row<=12:summary.write(row-1,0,label);formula(summary,f"B{row}",f"='02_Modelo'!B{row}",value)
        model.write("A17","IV observada: snapshot, no solver en Excel")
        model.write("B17",r.get("implied_volatility") if r.get("implied_volatility") is not None else "NO DISPONIBLE",fmt["pct"])
        sens=sheet("03_Sensibilidad","Escenarios de spot y volatilidad")
        sens.write_row("A5",["Factor spot","Spot","Precio teórico","Payoff vencimiento","Delta","Gamma","Vega por punto"],fmt["head"])
        for idx,row in enumerate(r["scenarios"],7):
            ratio=row["spot"]/i["spot"];sens.write(idx-1,0,ratio)
            formula(sens,f"B{idx}",f"=A{idx}*{s}",row["spot"])
            local_s=f"B{idx}";local_d1=d1.replace(s,local_s);local_d2=d2.replace(s,local_s)
            expr=px.replace(d1,local_d1).replace(d2,local_d2).replace(s,local_s)
            formula(sens,f"C{idx}","="+expr,row["price"])
            formula(sens,f"D{idx}",f"=MAX({sign}*(B{idx}-{k}),0)",row["payoff"])
            formula(sens,f"E{idx}",f"={sign}*{dq}*{cdf(sign+'*'+local_d1)}",row["delta"])
            formula(sens,f"F{idx}",f"={dq}*{pdf(local_d1)}/({local_s}*{v}*SQRT({t}))",row["gamma"])
            formula(sens,f"G{idx}",f"={local_s}*{dq}*{pdf(local_d1)}*SQRT({t})*.01",row["vega_per_vol_point"])
        chart=wb.add_chart({"type":"scatter","subtype":"straight"});last=len(r["scenarios"])+6
        for column,name in [(2,"Teórico antes de vencimiento"),(3,"Payoff al vencimiento")]:chart.add_series({"name":name,"categories":["03_Sensibilidad",6,1,last-1,1],"values":["03_Sensibilidad",6,column,last-1,column]})
        chart.set_x_axis({"name":"Spot"});chart.set_y_axis({"name":"Precio / payoff por unidad"});summary.insert_chart("D7",chart)
        input_last=15
    elif kind=="bond":
        params=[("Nominal",i["face"]),("Cupón decimal anual",i["coupon_rate"]),("Vencimiento / grid fijo",i["maturity_years"]),("Frecuencia / grid fijo",i["frequency"]),("Fracción liquidación / grid fijo",i["settlement_fraction"]),("Tipo cero anual efectivo",i["zero_rate"]),("Dirty observado opcional",i.get("market_dirty_price")),("Moneda",i["currency"])]
        for row,(label,value) in enumerate(params,7):input_row(row,label,value,editable=row not in {9,10,11,14})
        inputs.write("A17","Cambiar calendario requiere regenerar el análisis. Nominal, cupón, curva y dirty observado son editables.",fmt["warning"])
        inputs.set_row(16,70)
        for row,low,high in [(7,1e-12,1e12),(8,0,1),(12,-.499999999,1)]:
            inputs.data_validation(f"B{row}",{"validate":"decimal","criteria":"between","minimum":low,"maximum":high,"error_type":"stop"})
        flows=sheet("02_Flujos","Calendario regular y valor presente")
        flows.write_row("A5",["Nº","Años a pago","Cupón","Principal","Flujo total","DF","PV","Tiempo × frecuencia"],fmt["head"])
        f="'01_Inputs'!$B$10";face="'01_Inputs'!$B$7";coupon="'01_Inputs'!$B$8";settle="'01_Inputs'!$B$11";rate="'01_Inputs'!$B$12"
        n=len(r["cashflows"]);last=6+n
        for idx,row in enumerate(r["cashflows"],7):
            number=idx-6;flows.write(idx-1,0,number)
            formula(flows,f"B{idx}",f"=A{idx}/{f}-{settle}",row["time"])
            coupon_value=i["face"]*i["coupon_rate"]/i["frequency"]
            formula(flows,f"C{idx}",f"={face}*{coupon}/{f}",coupon_value)
            formula(flows,f"D{idx}","="+face if number==n else "=0",i["face"] if number==n else 0)
            formula(flows,f"E{idx}",f"=C{idx}+D{idx}",row["amount"])
            formula(flows,f"F{idx}",f"=(1+{rate})^(-B{idx})",row["discount_factor"])
            formula(flows,f"G{idx}",f"=E{idx}*F{idx}",row["pv"])
            formula(flows,f"H{idx}",f"=B{idx}*{f}",row["time"]*i["frequency"])
        model=sheet("03_Modelo","Precio, YTM y riesgo de tipos")
        times=f"'02_Flujos'!$B$7:$B${last}";cfs=f"'02_Flujos'!$E$7:$E${last}"
        calculations=[(7,"Dirty del modelo",f"SUM('02_Flujos'!G7:G{last})",r["dirty"]),
            (8,"Cupón corrido",f"{face}*{coupon}*{settle}",r["accrued"]),(9,"Clean del modelo","B7-B8",r["clean"]),
            (10,"Dirty base de analítica","IF(ISNUMBER('01_Inputs'!B13),'01_Inputs'!B13,B7)",r["analytics_price"])]
        for row,label,expr,val in calculations:model.write(row-1,0,label);formula(model,f"B{row}","="+expr,val)
        ytm=sheet("04_YTM","YTM / bisección transparente")
        ytm.write_row("A5",["Iteración","Límite inferior","Límite superior","Punto medio","Precio en punto medio","Dirty objetivo"],fmt["head"])
        lo=-.95*i["frequency"];hi=10.;target=r["analytics_price"]
        # Sixty bisections resolve more precision than financial inputs justify.
        for iteration in range(60):
            row=iteration+7;mid=(lo+hi)/2
            price=sum(cf["amount"]/(1+mid/i["frequency"])**(i["frequency"]*cf["time"]) for cf in r["cashflows"])
            ytm.write(row-1,0,iteration+1)
            formula(ytm,f"B{row}",f"=-.95*{f}" if iteration==0 else f"=IF(E{row-1}>F{row-1},D{row-1},B{row-1})",lo)
            formula(ytm,f"C{row}","=10" if iteration==0 else f"=IF(E{row-1}>F{row-1},C{row-1},D{row-1})",hi)
            formula(ytm,f"D{row}",f"=(B{row}+C{row})/2",mid)
            formula(ytm,f"E{row}",f"=SUMPRODUCT({cfs}/(1+D{row}/{f})^({f}*{times}))",price,array=True)
            formula(ytm,f"F{row}","='03_Modelo'!$B$10",target)
            if price>target:lo=mid
            else:hi=mid
        model.write("A17","Validación de raíz YTM")
        formula(model,"B17",'=IF(ABS(\'04_YTM\'!E66-B10)<=MAX(0.000000000001,ABS(B10))*0.00000001,"PASS","NO DISPONIBLE: FUERA DE RANGO")',"PASS","warning")
        model.write("A11","YTM nominal convertible m veces");formula(model,"B11",'=IF(B17="PASS",\'04_YTM\'!D66,"NO DISPONIBLE")',r["ytm"],"pct")
        discounted=f"{cfs}/(1+$B$11/{f})^({f}*{times})"
        for row,label,expr,val in [(12,"Duración Macaulay",f"SUMPRODUCT({times},{discounted})/$B$10",r["macaulay_duration"]),
            (13,"Duración modificada",f"B12/(1+B11/{f})",r["modified_duration"]),
            (14,"DV01 monetario", "B10*B13*.0001",r["dv01"]),
            (15,"Convexidad",f"SUMPRODUCT({discounted},{times}*({times}+1/{f}))/($B$10*(1+$B$11/{f})^2)",r["convexity"])]:
            model.write(row-1,0,label);formula(model,f"B{row}",f'=IF(ISNUMBER($B$11),{expr},"NO DISPONIBLE")',val,array=row in {12,15})
        for row,label,key,ref in [(7,"Dirty del modelo","dirty","B7"),(8,"Clean del modelo","clean","B9"),(9,"Cupón corrido","accrued","B8"),(10,"YTM nominal","ytm","B11"),(11,"Duración modificada","modified_duration","B13"),(12,"DV01","dv01","B14"),(13,"Convexidad","convexity","B15")]:
            summary.write(row-1,0,label);formula(summary,f"B{row}","='03_Modelo'!"+ref,r[key],"pct" if key=="ytm" else "num")
        sens=sheet("05_Sensibilidad","Curva plana anual efectiva / escenarios")
        sens.write_row("A5",["Shock tipo cero","Tipo cero efectivo","Dirty","Clean"],fmt["head"])
        for row,scenario in enumerate(r["rate_scenarios"],7):
            sens.write(row-1,0,scenario["zero_rate"]-i["zero_rate"],fmt["pct"])
            formula(sens,f"B{row}",f"={rate}+A{row}",scenario["zero_rate"],"pct")
            formula(sens,f"C{row}",f"=SUMPRODUCT({cfs}/(1+B{row})^{times})",scenario["dirty"],array=True)
            formula(sens,f"D{row}",f"=C{row}-'03_Modelo'!$B$8",scenario["clean"])
        chart=wb.add_chart({"type":"scatter","subtype":"straight"});chart.add_series({"name":"Dirty de curva","categories":["05_Sensibilidad",6,1,len(r["rate_scenarios"])+5,1],"values":["05_Sensibilidad",6,2,len(r["rate_scenarios"])+5,2]});chart.set_x_axis({"name":"Tipo cero efectivo","num_format":"0.0%"});chart.set_y_axis({"name":"Importe por nominal"});summary.insert_chart("D7",chart)
        input_last=14
    else:
        input_row(7,"Participaciones",Decimal(i["units"]))
        inputs.data_validation("B7",{"validate":"decimal","criteria":"greater than","value":0,"error_type":"stop"})
        row=10
        inputs.write("A9","Activos en moneda común",fmt["head"])
        for value in i["assets"]:input_row(row,"Activo "+str(row-9),Decimal(value));row+=1
        assets_end=row-1;liab_start=row+2
        inputs.write(row,0,"Pasivos en moneda común",fmt["head"])
        row=liab_start
        for value in i["liabilities"]:input_row(row,"Pasivo "+str(row-liab_start+1),Decimal(value));row+=1
        liab_end=row-1
        model=sheet("02_Modelo","NAV contable / puente de patrimonio")
        for n,label,expr,val in [(7,"Total activos",f"SUM('01_Inputs'!B10:B{assets_end})",Decimal(r["total_assets"])),
            (8,"Total pasivos",f"SUM('01_Inputs'!B{liab_start}:B{liab_end})" if liab_end>=liab_start else "0",Decimal(r["total_liabilities"])),
            (9,"Patrimonio neto","B7-B8",Decimal(r["net_assets"])),(10,"NAV por participación","B9/'01_Inputs'!B7",Decimal(r["nav"]))]:
            model.write(n-1,0,label);formula(model,f"B{n}","="+expr,val)
            summary.write(n-1,0,label);formula(summary,f"B{n}",f"='02_Modelo'!B{n}",val)
        inputs.write(row+2,0,"Excel conserva 15 dígitos significativos; columna C preserva el importe decimal original como texto.",fmt["warning"])
        chart=wb.add_chart({"type":"column"});chart.add_series({"name":"Patrimonio","categories":"='02_Modelo'!$A$7:$A$9","values":"='02_Modelo'!$B$7:$B$9"});summary.insert_chart("D7",chart)
        input_last=max(7,liab_end,assets_end)
    summary.write("A17","Amarillo: inputs editables. Gris: original o estructura. Las cifras de mercado son manuales.",fmt["warning"])
    summary.set_row(16,70);summary.set_row(19,70)
    summary.write("A20","Vigencia de snapshots derivados")
    formula(summary,"B20",f'=IF(SUMPRODUCT(--(\'01_Inputs\'!B7:B{input_last}<>\'01_Inputs\'!D7:D{input_last}))=0,"ORIGINAL","INPUTS MODIFICADOS: REGENERAR ESCENARIOS/CONTROLES")',"ORIGINAL","warning")
    checks=sheet("06_Controles","Controles del snapshot original")
    checks.write_row("A5",["Control","Estado","Detalle"],fmt["head"]);checks.set_column(2,2,90)
    for row,check in enumerate(snapshot["checks"],7):checks.write_row(row-1,0,[check["check"],check["status"],check["detail"]])
    for row in range(6,6+len(snapshot["checks"])):checks.set_row(row,48,fmt["text"])
    notes=sheet("07_Metodologia","Definiciones, unidades y límites")
    notes.set_column(1,1,100)
    row=6
    for key,value in snapshot["definitions"].items():notes.write(row,0,key,fmt["head"]);notes.write(row,1,value,fmt["text"]);notes.set_row(row,42);row+=1
    for warning in snapshot["warnings"]:notes.merge_range(row,0,row,4,warning,fmt["warning"]);notes.set_row(row,42);row+=1
    notes.write(row+1,0,"Snapshot ID");notes.write(row+1,1,snapshot.get("id","unpersisted"))
    wb.close()
    return validate_xlsx(stream.getvalue(),["00_Resumen","01_Inputs","06_Controles","07_Metodologia"])
