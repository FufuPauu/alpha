"""Evidence-constrained investment case and actionable information requirements."""
from datetime import datetime
from finding_alphas.market_data.models import number
from .alphas import digest
from .long_value import fundamental_arguments

VERSION="investment-memorandum-1"
TOPICS={"MULTIYEAR_REVENUE_GROWTH":"Crecimiento del negocio","MULTIYEAR_CASH_EARNINGS_RECONCILIATION":"Calidad de beneficio y caja",
    "RECEIVABLES_VS_SALES":"Cobros y circulante","INVENTORY_VS_SALES":"Inventario y obsolescencia",
    "OBSERVED_SHARE_DILUTION":"Dilución por acción","OBSERVED_RETURN_ON_CAPITAL_SPREAD":"Creación de valor sobre el capital"}


def thesis_evidence(snapshot, reviewed_price):
    """Reprice frozen valuation scenarios against the quote used for the decision."""
    memo = snapshot.get("investment_memo") or {}
    valuation = snapshot.get("valuation") or {}
    quote = snapshot.get("quote") or {}
    original_price = number(quote.get("price"))
    current_price = number(reviewed_price)
    comparison = number((valuation.get("assumptions") or {}).get("comparison_price"))
    if comparison is None and quote.get("currency") == snapshot.get("reporting_currency"):
        comparison = original_price
    scenarios = []
    if original_price and comparison and current_price and min(original_price, comparison, current_price) > 0:
        for name, scenario in (valuation.get("scenarios") or {}).items():
            value = number(scenario.get("price"))
            if value is not None:
                quote_value = value * original_price / comparison
                scenarios.append(dict(name=name, value_per_share=quote_value,
                                      gap_to_price=quote_value / current_price - 1))
    return dict(currency=quote.get("currency"), reviewed_price=current_price, scenarios=scenarios,
                supporting_arguments=memo.get("supporting_arguments", []),
                challenging_arguments=memo.get("challenging_arguments", []),
                data_requests=memo.get("data_requests", []), disconfirmers=memo.get("disconfirmers", []))


def data_requirements(snapshot,decision):
    requests=[]
    def add(code,priority,question,source,blocks):
        if not any(r["code"]==code for r in requests):requests.append(dict(code=code,priority=priority,
            question=question,preferred_source=source,blocks=blocks,status="OPEN"))
    m=snapshot.get("metrics") or {}
    for r in decision.get("reasons",[]):
        if r.get("state") in {"MISSING","CONFLICT"}:
            add(r["code"],10,"Obtener y conciliar el dato requerido por "+r["code"],"Estados publicados y fuente de cotización",True)
    for key,question in [("interest_coverage","Conciliar gasto financiero, cobertura y coste de refinanciación"),
        ("net_debt_to_ebitda","Conciliar deuda, efectivo y EBITDA normalizado"),
        ("fcf_conversion","Reconciliar beneficio, CFO, capex y caja libre a través del ciclo")]:
        if m.get(key) is None:add(key.upper(),8,question,"Notas de cuentas anuales",False)
    evidence=snapshot.get("primary_evidence") or {}
    if not any(d.get("financial_disclosure") for d in evidence.get("documents",[])):add("PRIMARY_DISCLOSURES",9,"Leer riesgos, deuda, asignación de capital y cambios del negocio en documentos primarios","SEC o sitio del emisor",False)
    add("MATURITY_LADDER",7,"Obtener vencimientos de deuda y liquidez comprometida; contrastar refinanciación adversa","Notas de deuda del emisor",False)
    add("COMPETITIVE_ECONOMICS",6,"Contrastar cuota, retención, precio/volumen y retorno de la nueva reinversión","Informes y presentaciones operativas del emisor",False)
    if not (snapshot.get("macro_context") or {}).get("point_in_time_verified"):
        add("DATED_MACRO",7,"Obtener macro con fecha de disponibilidad y exposición geográfica del emisor","Fuentes oficiales y desglose geográfico",False)
    return sorted(requests,key=lambda r:(-r["priority"],r["code"]))


def investment_memo(snapshot,filters, *, decision=None):
    from finding_alphas.portfolio.policy import evaluate
    stamp=datetime.fromisoformat(snapshot["as_of"])
    decision=decision or evaluate(snapshot,filters,clock=lambda:stamp)
    m=snapshot.get("metrics") or {};v=snapshot.get("valuation") or {};a=v.get("assumptions") or {}
    arguments=fundamental_arguments(snapshot)
    for argument in arguments:
        topic=argument["topic"];value=argument["observed"]
        argument["title"]=TOPICS.get(topic,topic)
        if topic=="MULTIYEAR_CASH_EARNINGS_RECONCILIATION":
            display=f"{value:.2f}".replace(".",",")+" veces CFO / beneficio"
            if value>=.9:argument["implication"]="La caja operativa agregada cubre el beneficio observado; contrastar capex, circulante y partidas no recurrentes antes de extrapolar caja libre."
        elif topic in {"RECEIVABLES_VS_SALES","INVENTORY_VS_SALES","OBSERVED_RETURN_ON_CAPITAL_SPREAD"}:display=f"{value*100:.2f}".replace(".",",")+" p.p."
        else:display=f"{value*100:.2f}".replace(".",",")+" %"+(" anual" if topic=="MULTIYEAR_REVENUE_GROWTH" else " acumulado")
        argument["observed_text"]=display
        periods=argument.get("periods") or []
        argument["period_label"]=min(periods)+" a "+max(periods) if periods else "Periodo no registrado"
    positives=[r for r in arguments if r["direction"]=="SUPPORT"]
    negatives=[r for r in arguments if r["direction"]=="CHALLENGE"]
    blockers=[r["code"] for r in decision["reasons"]]
    long=snapshot.get("long_horizon_value") or {}
    cases=[]
    comparison=a.get("comparison_price")
    for name,s in (v.get("scenarios") or {}).items():
        price=s.get("price")
        cases.append(dict(name=name,value_per_share=price,currency=snapshot.get("reporting_currency"),
            value_gap=price/comparison-1 if comparison and price is not None else None,
            discount_rate=s.get("discount_rate"),growth=s.get("growth"),margin=s.get("margin")))
    minimum=(decision.get("adaptation") or {}).get("value_trap",{})
    requirements=data_requirements(snapshot,decision)
    status="QUANTITATIVE_CASE_REQUIRES_PORTFOLIO_AND_EXECUTION_REVIEW" if decision["eligible"] else "RESEARCH_OR_REJECTION_REQUIRED"
    narrative=[f"{snapshot.get('name',snapshot['symbol'])}: se evalúa {decision['strategy']} con la política {decision['version']}.",
        "La tesis cuantitativa supera los filtros del dossier; el tamaño y la ejecución se deciden con toda la cartera." if decision["eligible"] else
        "La evidencia actual no autoriza una nueva compra: "+", ".join(blockers[:6])+"."]
    if positives:narrative.append("Apoyos documentados: "+", ".join(r["title"] for r in positives)+".")
    if negatives:narrative.append("Objeciones documentadas: "+", ".join(r["title"] for r in negatives)+".")
    return dict(version=VERSION,as_of=snapshot["as_of"],analysis_id=snapshot["id"],symbol=snapshot["symbol"],status=status,
        method="EVIDENCE_CONSTRAINED_FINANCIAL_ARGUMENTS",policy_version=decision["version"],narrative=narrative,
        supporting_arguments=positives,challenging_arguments=negatives,other_arguments=[r for r in arguments if r["direction"]=="NEUTRAL"],
        valuation_cases=cases,tail_scenarios=long.get("scenario_losses",{}),
        value_trap=minimum,adaptive_thresholds=decision.get("adaptation"),data_requests=requirements,
        disconfirmers=[dict(trigger="Deterioro de caja y beneficio reconciliado",measurement="FCF, CFO/beneficio y circulante",response="Revisar o invalidar tesis antes de ampliar"),
            dict(trigger="Refinanciación inviable o dilución forzada",measurement="Cobertura, vencimientos y valor por acción",response="Recalcular escenario adverso y exposición"),
            dict(trigger="Desaparición del margen de seguridad",measurement="Precio observado frente a escenarios actualizados",response="Comparar mantener, reducir y recuperar capital")],
        capital_decision=dict(status="REQUIRES_CURRENT_PORTFOLIO",alternatives=["WAIT","ENTRY_OR_REENTRY","HOLD_OR_ADD","TRIM_OR_EXIT","CAPITAL_RECOVERY"],
            interpretation="Son alternativas a evaluar; no se afirma que todas resulten ejecutables o hayan sido optimizadas en el dossier"),
        learning_contract=dict(horizons=[21,63,252],outcome_dimensions=["retorno relativo neto","coste de ejecución","cumplimiento del proceso","riesgo aceptado"],
            rule="Aciertos y pérdidas alimentan evidencia madura; cambios de puntuación solo tras validación cronológica y por cohorte"),
        limitations=["Las conclusiones se limitan a las fuentes disponibles; una observación contable no demuestra ventaja competitiva futura.",
            "El valor de escenario no es una rentabilidad bursátil esperada ni una garantía de ejecución."],
        input_sha256=digest(dict(analysis=snapshot["id"],metrics=m,assumptions=a,evidence=snapshot.get("primary_evidence"))))
