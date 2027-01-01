"""Evidence-based qualitative context; unknown narratives never become buy facts."""
from datetime import datetime,timedelta
from math import isfinite

from .macro_brain import PRICE_INDICES, company_macro


def transmission_context(snapshot, *, as_of):
    """Testable macro-to-issuer chains; no probability assigned to a narrative."""
    macro=snapshot.get("macro_context") or {};metrics=snapshot.get("metrics") or {}
    try:
        available=datetime.fromisoformat(macro["available_at"])
        dated=available.tzinfo is not None and timedelta(0)<=as_of-available<=timedelta(days=3)
    except (KeyError,TypeError,ValueError):dated=False
    measures=macro.get("measures",{}) if dated else {}
    chains=[]
    def finite(value):return isinstance(value,(int,float)) and isfinite(value)
    credit=measures.get("US_CREDIT_SPREAD");debt=metrics.get("net_debt_to_ebitda")
    coverage=metrics.get("interest_coverage")
    if finite(credit) and finite(debt):
        chains.append(dict(channel="CREDIT_REFINANCING",macro_field="US_CREDIT_SPREAD",macro_value=credit,
            issuer_field="net_debt_to_ebitda",issuer_value=debt,
            pressure_observed=credit>=5 and debt>=3,
            hypothesis="El crédito caro puede elevar el coste de refinanciación de un emisor endeudado",
            falsifier="Verificar vencimientos, deuda a tipo fijo, caja y líneas comprometidas",
            exposure_verified=False,scope="US credit proxy; issuer funding geography unverified"))
    geography = company_macro(snapshot,as_of=as_of)
    basket = geography["market_indicators"] if geography else []
    inflation_row = next((row for row in basket if row["series"] in PRICE_INDICES
                          and row["status"]=="AVAILABLE"),None)
    inflation = inflation_row["value"]/100 if inflation_row else measures.get("US_INFLATION_YOY") if not geography else None
    margin=metrics.get("operating_margin")
    if finite(inflation) and finite(margin):
        chains.append(dict(channel="INPUT_COSTS",macro_field=inflation_row["series"] if inflation_row else "US_INFLATION_YOY",macro_value=inflation,
            issuer_field="operating_margin",issuer_value=margin,
            pressure_observed=inflation>.04 and margin<.10,
            hypothesis="La inflación puede presionar costes y circulante cuando el margen es estrecho",
            falsifier="Contrastar precio/volumen, contratos de compra y capacidad de trasladar costes",
            exposure_verified=False,scope=inflation_row["label"] if inflation_row else "Inflación de EE. UU. como referencia"))
    return dict(status="DATED_PARTIAL_CONTEXT" if dated else "MACRO_MISSING_STALE_OR_FUTURE",
        available_at=macro.get("available_at"),chains=chains,interest_coverage=coverage,geography=geography,
        pending=["ISSUER_REVENUE_COST_GEOGRAPHY","DEBT_MATURITY_LADDER","PRICING_POWER_AND_CONTRACTS"],
        interpretation="Hipótesis económicas contrastables; los umbrales son reglas expertas, sin ajuste automático de rentabilidades")


def qualitative_context(snapshot, *, as_of):
    control=snapshot.get("controls") or {};metrics=snapshot.get("metrics") or {}
    hard=[];observed=[];pending=[]
    if (snapshot.get("information_audit") or {}).get("blocking"):hard.append("SOURCE_INTEGRITY")
    if control.get("conflicting_fields"):hard.append("CONFLICTING_ACCOUNTS")
    if control.get("balance") not in {None,"PASS"}:hard.append("BALANCE_RECONCILIATION")
    for field,label in (("free_cash_flow","CASH_GENERATION"),("roiic_5y","INCREMENTAL_CAPITAL_RETURN"),
                        ("operating_margin","OPERATING_PROFITABILITY")):
        value=metrics.get(field)
        if value is None:pending.append(label)
        else:observed.append(dict(topic=label,value=value,interpretation="POSITIVE" if value>0 else "NONPOSITIVE"))
    disclosures=[f for f in snapshot.get("filings",[]) if f.get("date") and f["date"]<=str(as_of.date())]
    pending.extend(["DISCLOSURE_CONTENT_AND_CATALYST_CAUSALITY","FORWARD_COMPETITIVE_POSITION",
                    "VERIFIED_INTRADAY_LIQUIDITY"])
    documents=[]
    for doc in (snapshot.get("primary_evidence") or {}).get("documents",[]):
        try:
            received=datetime.fromisoformat(doc["retrieved_at"])
            if received.tzinfo is None or received>as_of:continue
            if doc.get("published_on") and doc["published_on"]>=str(as_of.date()):continue
        except (KeyError,TypeError,ValueError):continue
        documents.append(dict(id=doc.get("id"),url=doc.get("url"),topics=doc.get("topic_mentions",[]),
            financial_disclosure=bool(doc.get("financial_disclosure")),
            interpretation="Menciones del documento; no determinan dirección ni materialización del riesgo"))
    memo=snapshot.get("investment_memo") or {}
    from .financial_models import model_context_at
    context=model_context_at(snapshot.get("financial_model_context") or {},as_of)
    return dict(version="evidence-context-2",status="HARD_EVIDENCE_ISSUE" if hard else "DOCUMENTED_WITH_OPEN_QUESTIONS",
        hard_issues=hard,observed=observed,pending=pending,source_disclosures=len(disclosures),
        macro_transmission=transmission_context(snapshot,as_of=as_of),primary_documents=documents,
        supporting_arguments=memo.get("supporting_arguments",[]),challenging_arguments=memo.get("challenging_arguments",[]),
        financial_models=context or None,
        falsifiers=memo.get("disconfirmers",[]),
        latest_disclosure=max((f["date"] for f in disclosures),default=None),
        interpretation="Contexto basado en datos documentados; la ausencia de revisión cualitativa no se convierte en certeza o probabilidad de éxito")
