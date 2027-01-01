'''Short investment dossier. Full precision replay and traces travel inside the report.'''
from collections import Counter

from ..portfolio.hub_adaptive import signal, valid_inputs


def num(x):
    return "N/D" if x is None else f"{x:,.2f}".translate(str.maketrans(",.",".,"))


def pct(x):
    return "N/D" if x is None else num(100*x)+" %"


def million(x):
    return num(x/1e6) if x is not None else "N/D"


def output(name,result,symbol):
    data = result.get("forecasts",{}).get(symbol,{})
    if result.get("latest_active_return",{}).get(symbol) is not None:
        return "Retorno relativo a efectivo al 0% de "+pct(result["latest_active_return"][symbol])
    if data.get("predicted_close"):
        return "Cierre del quinto paso de "+num(data["predicted_close"][-1])+". Calendario aproximado."
    if data.get("chronos_sample_mean") is not None:
        return "Media de muestras Chronos de "+pct(data["chronos_sample_mean"])
    if name=="finer" and result.get("encoder"):
        return "Codificación SEC-BERT. Sin clasificador supervisado de etiquetas XBRL."
    if result.get("predictions"):
        counts = Counter(p.get("label") or p.get("answer") for p in result["predictions"])
        return "Textos con tono "+", ".join(f"{label} ({counts[k]})" for k,label in
                      [("positive","positivo"),("neutral","neutro"),("negative","negativo")])
    return result["status"]


def analytical_pages(book,s,review):
    v,t,m = s["valuation"],s["thesis"],s["macro"]
    a,q,c = v["assumptions"],float(s["quote"]["price"]),s["reporting_currency"]
    base,stats = v["scenarios"]["BASE"],v.get("uncertainty")
    method = "Beneficio residual" if s["financial"] else "Descuento de flujos libres"
    industry = s["company"]["industry"].split(" (")[0]
    book.page("Dictamen",f"{s['symbol']}   /   {industry}   /   {s.get('isin') or 'ISIN pendiente'}",title=s["name"])
    positive = t["combined"]>0 and t["objective"]>0
    book.headline(f"Valor conjunto de {num(t['combined'])} {c} por acción" if positive else "Sin objetivo de precio fiable")
    price_day = s["quote"]["observed_at"][:10]
    book.text(f"El precio observado el {price_day} fue de {num(q)} {c}. " +
              (f"La diferencia frente al mercado es del {pct(t['combined_upside'])}. No hay fecha prevista de convergencia."
               if positive else "Un valor residual negativo es un déficit del modelo. No equivale a una cotización ni a una pérdida superior al capital invertido."))
    book.table(["Lectura","Valor en "+c,"Diferencia","Método"],[
        [label,num(t[key]),pct(t[key]/q-1) if t[key]>0 else "N/D",method] for key,label,method in (
        ("objective","Objetiva",method),
        ("subjective","Subjetiva","Escenarios con pesos razonados"),
        ("combined","Conjunta","70% objetiva y 30% subjetiva"))],[1,.85,.85,1.9])
    book.plot([(r["date"],r["close"]) for r in s["sparkline"]],"Precio de mercado en "+c)
    book.headline("Criterio de cartera simulada")
    reason = valid_inputs(s)
    if reason:
        book.text(reason + ". Sin asignación nueva con este informe.")
    else:
        metrics = signal(s,dict(estimate=0.,weight=0.))
        book.text(f"Retorno anual neto si el precio alcanza el valor conjunto en tres años: {pct(metrics['model_net'])}. "
                  f"Mínimo anual exigido {pct(metrics['annual_hurdle'])}. " + (metrics["entry_blocker"] or "Cumple los criterios fundamentales de entrada."))
    if stats:
        book.text(f"El 80% central de los escenarios simulados se sitúa entre {num(stats['p10'])} y {num(stats['p90'])} {c}. "
                  f"Mediana de {num(stats['p50'])} {c}. El intervalo depende de los supuestos y no mide la probabilidad de ganar.")
    book.text(f"Financial Hub MCP   /   {len(review['checks'])} controles superados   /   Cálculos y evidencia adjuntos en calculos.json",small=True)

    book.page("Tesis","El juicio es sistemático. Los umbrales y los pesos son supuestos de análisis.",title="Qué sostiene la valoración")
    book.table(["Factor","Sesgo","Evidencia"],[[d["title"],{-1:"Adverso",0:"Neutro",1:"Favorable"}[d["score"]],d["reason"]]
        for d in t["drivers"]] or [["Cobertura","Neutro","Datos insuficientes"]],[1.2,.7,2.7])
    book.headline("Construcción de la lectura subjetiva")
    book.text("El caso base conserva un 50%. Cada factor favorable transfiere 5 puntos del bajista al alcista. Un factor adverso invierte el traslado. Los pesos expresan criterio, sin probabilidades estimadas.")
    book.table(["Caso","Valor","Descuento","Peso","Aportación"],[
        [key.capitalize(),num(v["scenarios"][key]["price"]),pct(v["scenarios"][key]["discount_rate"]),pct(w),
         num(w*v["scenarios"][key]["price"])] for key in ("BAJISTA","BASE","ALCISTA") for w in [t["weights"][key]]])
    book.text(f"La suma ponderada da {num(t['subjective'])} {c}. Mantener un 70% de peso en el modelo base limita el ajuste final a {num(t['combined']-t['objective'])} {c} por acción.")
    book.headline("Qué obligaría a revisar la tesis")
    for item in t["risks"]:
        book.text(item)
    book.text("Indicadores sectoriales a contrastar. "+str(s["research_scope"]["drivers"]),small=True)
    earnings = s["company"].get("next_earnings") or {}
    if isinstance(earnings,dict) and earnings.get("releaseAt"):
        book.text("Próximos resultados según Financial Hub, "+earnings["releaseAt"][:10]+". Verificar la fecha con el emisor.",small=True)

    curve = m["curve"]
    book.page("Macro",f"Divisa de análisis {c}   /   Información disponible a {m['cut']}   /   Financial Hub MCP",title="Entorno macro y coste de capital")
    if curve:
        book.text(f"{curve['code']} del {curve['date']}. A dos años, {pct(curve['two_year'])}. A diez años, {pct(curve['ten_year'])}. Equivalente efectivo anual del tramo largo de {pct(curve['annual_rate'])}.")
    if m["indicators"]:
        book.table(["Indicador","Dato","Cambio (pb)","Periodo","Disponible"],[
            [x["label"]+(" (prov.)" if x["provisional"] else ""),pct(x["value"]),num(x["move_bp"]),x["date"],
             x["vintage"]+("*" if x["basis"]=="assumed_lag" else "")] for x in m["indicators"]],[1.65,.8,.93,1,1.1])
        book.text("Cambio frente a la observación anterior de cada serie. * Fecha estimada por desfase. Los datos pueden revisarse.",small=True)
    for line in t["readout"]:
        book.text(line)
    if m["missing"]:
        book.text("Sin cobertura vigente para "+", ".join(m["missing"])+".")
    book.headline("Sensibilidad al descuento")
    book.table(["Hipótesis","Tasa","Valor en "+c,"Frente al precio"],[
        [label,pct(rate),num(value),pct(value/q-1 if value is not None and value>0 else None)] for label,rate,value in (
            ("Bajada de 100 pb",t["rate"]-.01,t["relief_price"]),("Base",t["rate"],t["objective"]),
            ("Subida de 100 pb",t["rate"]+.01,t["stress_price"]),("Curva local",t["anchor_rate"],t["anchor_price"]))],[1.6,1,1,1])
    book.text(t["anchor_limitation"] or f"Referencia con beta supuesta de 1, prima de renta variable del {pct(a['equity_risk_premium'])} y prima país del {pct(a['country_risk_premium'])}. "+
              ("Se usa el coste propio." if s["financial"] else "El coste medio pondera capitalización y deuda contable después de impuestos."),small=True)
    book.text("Modo de descuento aplicado. "+a["discount_basis"]+". La sensibilidad recalcula el modelo manteniendo constantes los supuestos operativos.",small=True)

    book.page("Fundamentales","Importes en millones de "+c+". Ejercicios ordenados desde el más reciente.",title="Resultados y calidad del negocio")
    years = s["annual"][:5]
    lines = [("revenue","Ventas"),("ebit","Resultado operativo"),("net_income","Beneficio"),("cfo","Flujo operativo"),
             ("capex","Inversión"),("cash","Caja"),("debt","Deuda"),("common_equity","Patrimonio común"),("shares_outstanding","Acciones al cierre")]
    book.table(["Partida"]+[y["period_end"][:4] for y in years],[[label]+[million(y["values"].get(key)) for y in years]
               for key,label in lines if any(key in y["values"] for y in years)],[1.7]+[1]*len(years))
    book.headline("Riesgo histórico y liquidez")
    risk = s["risks"]
    book.table(["Volatilidad anual","Caída máxima","Pérdida de cola 95%","Negociado diario"],[
        [pct(risk.get("annualized_volatility")),pct(risk.get("max_drawdown")),pct(risk.get("expected_shortfall_95")),
         million(s["metrics"].get("daily_turnover_eur"))+" M EUR"]])
    book.text("La pérdida de cola usa retornos diarios originales. El volumen monetario medio de 20 sesiones utiliza el cambio de referencia del cierre.",small=True)
    book.headline("Límites de la evidencia")
    for line in s["warnings"][:6]:
        book.text(line,small=True)

    book.page("Modelo",f"{method}   /   {a['years']} años de proyección   /   Importes en millones de {c}",title="Del negocio al valor por acción")
    if "consensus" in t:
        periods = t["consensus"]
        if periods:
            book.text(f"Con las cuentas históricas, el caso base vale {num(t['historical_price'])} {c} por acción. "
                      f"Al aplicar el consenso de {periods[0]['fiscal_year']} a {periods[-1]['fiscal_year']} vale {num(t['objective'])} {c}.")
        else:
            book.text("Sin consenso anual utilizable. El caso base parte del histórico.")
    if v["method"]=="FCFF":
        book.text(f"Crecimiento inicial de {pct(v['projections'][0]['growth'])} y perpetuo de {pct(a['terminal_growth'])}. Margen terminal del {pct(a['terminal_margin'])}. ROIC de referencia del {pct(a['terminal_roic'])}.")
        book.table(["Año","Ventas","Margen","Reinv. / ventas","Flujo libre","Valor actual"],[
            [r["year"],million(r["revenue"]),pct(r["operating_margin"]),pct(r["reinvestment_ratio"]),million(r["fcff"]),million(r["present_value"])]
            for r in v["projections"]],[.52,1,.8,1,1,1])
        book.text(f"Los flujos explícitos suman {million(base['ev']-base['terminal_pv'])}. El terminal aporta {million(base['terminal_pv'])} adicionales, el {pct(t['terminal_share'])} del valor de empresa.")
        book.text(f"Valor de empresa de {million(base['ev'])} menos deuda neta de {million(a['net_debt'])} y otras participaciones de {million(a['non_common_claims'])}. El patrimonio resultante asciende a {million(base['equity'])}.")
    else:
        book.table(["Año","Resultado residual","Valor actual"],[[r["year"],million(r["residual_income"]),million(r["present_value"])] for r in v["projections"]])
        book.text(f"El patrimonio inicial de {million(v['projections'][0]['book'])} más los beneficios residuales descontados da el valor estimado del capital. El ROE converge al coste propio del {pct(a['discount_rate'])}. El reparto supuesto es del {pct(a['payout'])}.")
        if s["company"].get("book_equity_proxy"):
            book.text("Se usan patrimonio, beneficios y dividendos agregados. El valor atribuible a la acción ordinaria puede diferir si existen preferentes. La cartera queda bloqueada.",lead=True)
    book.text(f"Con {million(a['shares'])} millones de acciones al cierre fiscal se obtienen {num(v['price'])} {c} por acción.",lead=True)
    if stats:
        book.text(f"Simulación con {stats['accepted']} de {stats['draws']} muestras válidas. Semilla {a['seed']}. Las colas dependen de la distribución elegida.",small=True)
    if "capital_budget" in a:
        capital = a["capital_budget"]
        cases = a["terminal_margin_cases"]
        book.page("Sensibilidad", "FCFF · Supuestos de inversión y rentabilidad a largo plazo", title="Qué mueve la valoración")
        book.headline("Circulante y reinversión")
        description = {"NONCASH":"Activo corriente sin caja ni inversiones financieras menos pasivo corriente sin deuda financiera",
                       "TRADE_PROXY":"Aproximación comercial con clientes más existencias menos proveedores",
                       "INSUFFICIENT":"Faltan dos ejercicios comparables para estimar la intensidad del circulante"}
        book.text(description[capital["basis"]]+".")
        if capital["observations"]:
            book.text(f"Mediana sobre ventas de {len(capital['observations'])} ejercicios · {pct(capital['ratio'])}.")
        book.text(a["reinvestment_basis"])
        book.headline("Sensibilidad al margen operativo terminal")
        if v["scenarios"]["ALCISTA"]["price"] < v["price"] or v["scenarios"]["BAJISTA"]["price"] > v["price"]:
            book.text("Los escenarios están invertidos. Un mayor crecimiento exige reinversión y una tasa de descuento menor da más peso a los flujos negativos. Los nombres indican supuestos, no un orden de resultados.",lead=True)
        book.table(["Supuesto","Margen","Resultado por acción en "+c],[
            ["Histórico normalizado",pct(a["terminal_margin"]),num(v["price"])],
            *[[label,pct(cases[key]["margin"]),num(cases[key]["price"])] for key,label in
              (("lower","Un punto menos"),("higher","Un punto más"),("latest","Último ejercicio"))]])
        book.text("La tasa de descuento y el crecimiento no cambian. Se mantienen los ejercicios de consenso y se ajusta la trayectoria posterior del margen hasta el valor terminal.")
        if a["terminal_margin"]<=0:
            book.text("El histórico prolonga pérdidas operativas a perpetuidad. Contrasta los márgenes con la capacidad de recuperación del negocio antes de usar este modelo.",lead=True)
        if s.get("revision_of"):
            book.text("Revisión del informe "+s["revision_of"]+" con datos de la fecha original.",small=True)
