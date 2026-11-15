"""Portable data/matrix workbook exports from an immutable captured snapshot."""
from io import BytesIO
import json
import math
import xlsxwriter
from xlsxwriter.utility import xl_col_to_name
from reports.export_checks import validate_xlsx


def _book():
    stream=BytesIO()
    wb=xlsxwriter.Workbook(stream,{"in_memory":True,"strings_to_formulas":False,"strings_to_urls":False})
    return stream,wb,wb.add_format({"bold":True,"bg_color":"#17212B","font_color":"#FFB347"})


def build_data_workbook(result):
    """A failed valuation can still export authentic source observations."""
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    out,wb,header=_book()
    ws=wb.add_worksheet("Resumen")
    ws.set_column(0,0,30);ws.set_column(1,1,100)
    rows=[("Finding Alphas — datos capturados",result.get("ticker")),("Estado",result.get("status","PARTIAL")),
          ("Motivo",result.get("reason")),("Generado",result.get("generated_at")),("Divisa",data.get("currency")),
          ("Precio",data.get("price")),("Aviso","Este archivo contiene datos; no una valoración completada.")]
    rows.append(("Cobertura",result.get("coverage",{}).get("summary")))
    for i,row in enumerate(rows):ws.write_row(i,0,row,header if i==0 else None)
    st=wb.add_worksheet("Estados_reportados");st.freeze_panes(1,3);st.set_column(0,4,22);st.set_column(5,7,65)
    st.write_row(0,0,["Periodo","Divisa","Métrica","Valor","Unidad","Fuente","Código original","Fecha obtención"],header)
    i=1
    for period in data.get("statements",[]):
        for key,value in period.get("values",{}).items():
            if isinstance(value,dict):
                st.write_row(i,0,[period.get("period"),period.get("currency"),key,value.get("value"),value.get("unit"),value.get("source"),value.get("raw_code"),value.get("retrieved_at")]);i+=1
    prices=wb.add_worksheet("Precios");prices.write_row(0,0,["Fecha","Cierre","Volumen"],header);prices.set_column(0,2,22)
    for i,p in enumerate(data.get("price_history",[]),1):prices.write_row(i,0,[p.get("date"),p.get("close"),p.get("volume")])
    sources=wb.add_worksheet("Fuentes");sources.set_column(0,0,30);sources.set_column(1,1,120)
    sources.write_row(0,0,["Tipo","Detalles capturados"],header)
    for i,s in enumerate(data.get("sources",[]),1):sources.write_row(i,0,[s.get("id"),json.dumps(s,ensure_ascii=False)])
    controls=wb.add_worksheet("Controles");controls.set_column(0,0,50);controls.set_column(1,1,18);controls.set_column(2,2,110)
    controls.write_row(0,0,["Control / capa","Estado","Detalle"],header)
    items=list(result.get("checkpoints",[]))+[dict(check="L"+str(r["layer"])+" "+r["name"],status=r["status"],detail=r["reason"]) for r in result.get("coverage",{}).get("layers",[])]
    for i,c in enumerate(items,1):controls.write_row(i,0,[c.get("check"),c.get("status"),c.get("detail")])
    wb.close()
    return validate_xlsx(out.getvalue(),["Resumen","Estados_reportados","Precios","Fuentes"])


def build_matrix_workbook(result):
    out,wb,header=_book();tickers=result["tickers"];count=len(tickers)
    summary=wb.add_worksheet("Metodologia");summary.set_column(0,0,35);summary.set_column(1,1,100)
    for i,(k,v) in enumerate([(k,result.get(k)) for k in ("status","observations","start","end","covariance_method","shrinkage","condition_number","reason")]):
        summary.write_row(i,0,[k,v])
    for i,note in enumerate(result.get("warnings",[]),10):summary.write_row(i,0,["Limitación",note])
    for name,key in [("Correlacion","correlation"),("Covarianza_anual","covariance"),("Cov_muestral","sample_covariance"),("Autovectores","eigenvectors")]:
        ws=wb.add_worksheet(name);ws.freeze_panes(1,1);ws.set_column(0,len(tickers),18);ws.write_row(0,1,tickers,header)
        for i,row in enumerate(result[key],1):ws.write(i,0,tickers[i-1],header);ws.write_row(i,1,row)
    ws=wb.add_worksheet("Cartera");ws.set_column(0,5,24)
    ws.write_row(0,0,["Activo","Peso editable","Contribución vol","Fracción riesgo","Peso del snapshot","Vol anual modelo"],header)
    p=result.get("portfolio") or {}
    for i,t in enumerate(tickers,1):
        ws.write_row(i,0,[t,result["weights"][i-1],(p.get("risk_contributions") or [None]*len(tickers))[i-1],(p.get("risk_contribution_weights") or [None]*len(tickers))[i-1],result["weights"][i-1],math.sqrt(result["covariance"][i-1][i-1])])
    ws.write_row(len(tickers)+3,0,["Retorno hist. snapshot",p.get("historical_return"),"Volatilidad snapshot",p.get("annualized_volatility")])
    if p:
        count=len(tickers);end=xl_col_to_name(count)
        weights=f"$B$2:$B${count+1}";volrow=count+5
        covrange=f"'Covarianza_anual'!B2:{end}{count+1}"
        ws.write(count+4,0,"Volatilidad recalculada")
        ws.write_array_formula(f"B{volrow}",f"=SQRT(SUMPRODUCT({weights},MMULT({covrange},{weights})))",None,p["annualized_volatility"])
        ws.write(count+5,0,"Suma pesos")
        ws.write_formula(count+5,1,f"=SUM({weights})",None,sum(result["weights"]))
        ws.write(count+6,0,"Pesos válidos")
        ws.write_formula(count+6,1,f'=IF(AND(COUNT({weights})={count},SUM({weights})<=1.00000001,SUM({weights})>0,MIN({weights})>=0),"PASS","REVIEW")',None,"PASS")
        ws.data_validation(1,1,count,1,{"validate":"decimal","criteria":"between","minimum":0,"maximum":1,
            "input_title":"Peso long-only","input_message":"Usa un decimal entre 0 y 1. Suma hasta 1; el resto es efectivo sin remunerar.","error_message":"El peso debe ser numérico, entre 0 y 1."})
        ws.write(count+8,0,"Editar pesos en B; matriz y frontera siguen siendo snapshots de la muestra capturada.")
        concentration=result.get("concentration",{})
        ws.set_column(7,7,38);ws.set_column(8,8,80)
        ws.write(0,7,"Límite por activo",header);ws.write(1,7,concentration.get("configured_max_weight"))
        ws.data_validation("H2",{"validate":"custom","value":f'=OR(H2="",AND(ISNUMBER(H2),H2>0,H2<=1,H2*{count}>=1-0.00000001))',
            "input_title":"Límite por activo","input_message":"Decimal 0..1; vacío sin límite. Debe permitir sumar 1.","error_message":"Introduce un límite factible (0..1) o deja vacío."})
        ws.write(3,7,"Vacío: no se ha fijado un máximo")
        ws.write(count+9,0,"Índice Herfindahl (HHI)")
        ws.write_formula(count+9,1,f"=SUMSQ({weights})",None,sum(x*x for x in result["weights"]))
        ws.write(count+10,0,"Mayor peso actual")
        ws.write_formula(count+10,1,f"=MAX({weights})",None,max(result["weights"]))
        ws.write(count+11,0,"Activos efectivos")
        ws.write_formula(count+11,1,f'=IF(SUMSQ({weights})=0,"n.a.",1/SUMSQ({weights}))',None,concentration.get("effective_assets",1/sum(x*x for x in result["weights"])))
        ws.write(count+12,0,"Concentración actual")
        policy="SIN LÍMITE" if concentration.get("configured_max_weight") is None else "REVISAR" if concentration.get("status")=="POLICY_BREACH" else "DENTRO DEL LÍMITE"
        ws.write_formula(count+12,1,f'=IF($B${count+7}<>"PASS","PESOS INVÁLIDOS",IF($H$2="","SIN LÍMITE",IF(NOT(ISNUMBER($H$2)),"LÍMITE INVÁLIDO",IF(OR($H$2<=0,$H$2>1,$H$2*{count}<1-0.00000001),"LÍMITE INVÁLIDO",IF(MAX({weights})<=$H$2+0.00000001,"DENTRO DEL LÍMITE","REVISAR")))))',None,policy)
        snapshot_row=count+14
        ws.write(snapshot_row-1,0,"Estado de las estadísticas")
        originals=f"$E$2:$E${count+1}"
        ws.write_formula(snapshot_row-1,1,f'=IF(SUMPRODUCT(({weights}-{originals})*({weights}-{originals}))<0.00000000000000000001,"PESOS DEL SNAPSHOT","PESOS MODIFICADOS: RECALCULAR SHARPE Y COLAS EN LA APP")',None,"PESOS DEL SNAPSHOT")
        ws.set_column(1,1,26)
        for row,label,key in [(count+15,"Sharpe HAC del snapshot","historical_sharpe"),(count+16,"Sharpe IID del snapshot","historical_sharpe_iid")]:
            ws.write(row,0,label);value=p.get(key)
            if value is not None:ws.write_formula(row,1,f'=IF($B${snapshot_row}="PESOS DEL SNAPSHOT",{value:.17g},"RECALCULAR EN LA APP")',None,value)
        dependence=p.get("dependence_diagnostics",{})
        ws.write(count+18,0,"Base de Rf");ws.write(count+18,1,dependence.get("risk_free_basis","Rf constante del input, no serie histórica de cash"))
        ws.write(count+20,0,"Estrés de correlaciones");ws.write(count+20,1,p.get("correlation_stress",{}).get("annualized_volatility"))
        ws.write(count+21,0,"Volatilidad del snapshot; escenario hipotético con 80% de covarianza de correlación +1.")
        ws.write(count+22,0,"Editar el límite comprueba concentración; no recalcula la frontera ni estima una probabilidad futura.")
        for i in range(1,count+1):
            # INDEX extracts a COLUMN with the same vertical shape as weights.
            expression=f'=IF($B${volrow}=0,"n.a.",B{i+1}*SUMPRODUCT(INDEX({covrange},0,{i}),{weights})/$B${volrow})'
            ws.write_formula(i,2,expression,None,p["risk_contributions"][i-1])
            ws.write_formula(i,3,f'=IF($B${volrow}=0,"n.a.",C{i+1}/$B${volrow})',None,p["risk_contribution_weights"][i-1])
    fr=wb.add_worksheet("Frontera");fr.write_row(0,0,["Retorno histórico","Volatilidad"]+tickers,header)
    if p:ws.write(count+24,0,"Efectivo sin remunerar");ws.write_formula(count+24,1,f"=MAX(0,1-SUM(B2:B{count+1}))",None,result.get("cash_weight",0.))
    for i,r in enumerate(result.get("frontier",[]),1):fr.write_row(i,0,[r["historical_return"],r["volatility"]]+r["weights"])
    checks=wb.add_worksheet("Controles");checks.set_column(0,0,60);checks.set_column(1,1,100)
    for i,c in enumerate(result.get("checks",[])):checks.write_row(i,0,[c["check"],json.dumps(c,ensure_ascii=False)])
    wb.close()
    return validate_xlsx(out.getvalue(),["Correlacion","Covarianza_anual","Cartera","Controles"])
