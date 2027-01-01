"""A concise, reproducible per-operation memorandum from the frozen journal."""
from .dossier import Book,fmt,pct
from finding_alphas.portfolio.decision_labels import transaction_action


def decision_report(document):
    action=document.get("action_type") or transaction_action(document,document["side"])
    book=Book(dict(symbol=document["symbol"],as_of=document["at"]))
    book.page("Decisión",action["label"]+" | Operación simulada",title="Memoria de la operación")
    book.table(["Dato congelado","Resultado"],[
        ["Empresa / acción",document["symbol"]+" / "+action["label"]],
        ["Fecha",document["at"]],["Unidades",document.get("quantity")],
        ["Importe",fmt(document["amount_cents"]/100)+" EUR"],
        ["Precio de ejecución",str(document.get("fill_eur") or "No registrado")+" EUR"],
        ["Comisión",fmt(document["fees_cents"]/100)+" EUR" if document.get("fees_cents") is not None else "No registrada"],
    ],[1,2])
    book.headline("Justificación previa al resultado")
    for reason in document["reasons"]:book.text(reason)
    if document.get("presentation_warning"):book.text(document["presentation_warning"])
    if action["code"]=="FREE_CALL":book.text("Se recupera capital y se mantiene una posición residual expuesta a pérdidas. El término free call no implica una opción gratuita ni una ganancia garantizada.")
    context=document.get("decision_context") or {}
    book.table(["Dimensionamiento","Antes","Objetivo"],[
        ["Acciones",context.get("current_units"),context.get("target_units")],
        ["Peso sobre NAV neto",pct(context.get("current_weight")),pct(context.get("target_weight"))]], [1.3,1,1])
    if document.get("presentation_supplement"):book.text("Detalle recuperado de la decisión original ejecutada, sin modificar el expediente congelado.",small=True)
    case=document.get("investment_case") or {}
    if case:
        book.page("Tesis","Cifras y objeciones del análisis utilizado",title="Por qué esta empresa")
        if document.get("case_supplement"):book.text("Suplemento procedente del análisis original inmutable, disponible antes de la operación.",small=True)
        metrics=case.get("metrics") or {};v=case.get("valuation") or {};risk=case.get("risk") or {}
        book.table(["Evidencia al decidir","Dato"],[
            ["Valor estimado condicionado",fmt(v.get("price"))+" "+str(case.get("valuation_currency"))],
            ["Potencial condicionado / margen de seguridad",pct(v.get("upside"))+" / "+pct(metrics.get("margin_of_safety"))],
            ["ROIC / ROIIC a cinco años",pct(metrics.get("roic"))+" / "+pct(metrics.get("roiic_5y"))],
            ["FCF / beneficio",fmt(metrics.get("fcf_conversion"))+" veces"],
            ["Volatilidad / caída máxima histórica",pct(risk.get("annualized_volatility"))+" / "+pct(risk.get("max_drawdown"))],
        ],[1.4,1.8])
        for label,key in [("Apoyo","supports"),("Objeción","challenges")]:
            for arg in case.get(key,[])[:2]:book.text(label+": "+arg.get("title",arg["topic"])+". "+arg["implication"],small=True)
        tails=case.get("tail_scenarios") or {}
        if tails:
            worst=sorted(tails.items(),key=lambda kv:kv[1]["loss_vs_reference"],reverse=True)[:2]
            book.table(["Shock adverso condicionado","Pérdida de valor frente al precio"],[[name,pct(r["loss_vs_reference"])] for name,r in worst],[1.5,1.5])
        for trigger in case.get("disconfirmers",[])[:2]:book.text("Invalidaría la tesis: "+trigger["trigger"]+". "+trigger["response"],small=True)
        if case.get("missing_data"):book.text("Pendiente de contraste: "+"; ".join(case["missing_data"][:2]),small=True)
        book.text("Cifras del análisis de "+case["as_of"]+". El potencial condicionado no es una rentabilidad bursátil esperada.",small=True)
    book.page("Control","Qué se comprobó y qué falta validar",title="Riesgo, evidencia y aprendizaje")
    authorization=document.get("risk_authorization") or {}
    if authorization:
        book.table(["Comprobación al fill","Dato"],[
            ["NAV neto EUR",fmt(authorization.get("net_nav_cents",0)/100)],
            ["Capacidad de compra EUR",fmt(authorization.get("purchase_capacity_cents",0)/100)],
            ["Máximo por posición",pct(authorization.get("position_limit"))],
            ["Región / estilo",str(authorization.get("region"))+" / "+str(authorization.get("style"))],
        ],[1.3,2])
    else:book.text("El registro original no contiene el detalle numérico de autorización de riesgo. No se reconstruye con precios posteriores.")
    thesis=document.get("thesis") or {}
    changes=(thesis.get("adaptation") or {}).get("changes",[])
    if changes:book.table(["Umbral","Aplicado","Banda"],[[r["field"],fmt(r["effective"],4),str(r["band"])] for r in changes],[1.7,1,1])
    learning=document.get("learning_at_decision") or {}
    book.text("Aprendizaje aplicado al decidir: "+str(learning.get("status","No registrado"))+". Ajuste de utilidad: "+fmt(learning.get("adjustment"),4)+".")
    experience=((context.get("metrics") or {}).get("trade_learning") or {})
    book.text("Modelo separado de experiencia ejecutada: "+str(experience.get("status","Sin modelo validado registrado"))+".")
    book.text("El resultado se revisará a 21, 63 y 252 sesiones, con retorno relativo y costes. Se separarán cumplimiento del proceso, calidad de ejecución y resultado económico; una ganancia aislada no demuestra un acierto.")
    book.text("Expediente: "+document["event_id"],small=True)
    book.text("Análisis de origen: "+str(document.get("analysis_id"))+". Huella: "+str(document.get("analysis_sha256")),small=True)
    book.text("Alternativas: "+str((document.get("alternatives") or {}).get("status","No documentadas"))+". No se atribuyen comparaciones numéricas ausentes.",small=True)
    return book.finish()
