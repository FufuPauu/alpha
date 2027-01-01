'''Reproducible valuation and separate, bounded investment judgements.'''
from dataclasses import replace
from datetime import date, datetime

from .capital_cost import estimate_capital_cost
from .valuation import value_equity, adjacent


def anchored(params,macro,annual,capital,financial):
    curve = macro["curve"]
    if not curve:
        raise ValueError("Sin curva local vigente")
    reference = dict(rate=curve["annual_rate"],date=curve["date"],currency=macro["currency"],
                     source="Financial Hub MCP · "+curve["code"])
    rate,details = estimate_capital_cost(dict(beta=1.),annual,capital,reference,financial=financial,
        as_of=date.fromisoformat(macro["cut"]),equity_risk_premium=params.equity_risk_premium,
        country_premium=params.country_risk_premium)
    details["beta_basis"] = "Beta unitaria supuesta. Sin estimación de sensibilidad histórica."
    model = replace(params,discount_rate=rate,discount_mode="AUTO")
    model.validate(financial=financial)
    return model,details


def model_for(params,macro,years,price,financial):
    annual = years[0]["values"]
    try:
        anchored_model,details = anchored(params,macro,annual,price*annual["shares_outstanding"],financial)
    except ValueError as exc:
        return replace(params,discount_mode="SCENARIO"),None,None,str(exc)
    if params.discount_mode=="AUTO":
        return anchored_model,details,anchored_model,None
    return params,None,anchored_model,None


def price_model(params,macro,years,price,financial,sector,trace=None):
    model,details,_,_ = model_for(params,macro,years,price,financial)
    return value_equity(years,price,years[0]["values"]["shares_outstanding"],model,financial=financial,
        capital_assumptions=details,sector_key=sector,trace=trace,robust_roic=True)


def revalue_archived(snapshot):
    """Reprice a verified sector-model report at its original information cut."""
    from .hub_inputs import decode
    from .valuation import ModelInputs
    src = snapshot["financial_hub_mcp"]
    _, _, quote, years, _, _ = decode(src["captures"],snapshot["symbol"],datetime.fromisoformat(src["captured_at"]),
        modern=True,sector_models=True,forward_inputs=True)
    v = price_model(ModelInputs(**snapshot["hub_parameters"]),snapshot["macro"],years,float(quote.price),
                    snapshot["financial"],snapshot["research_scope"]["sector_key"])
    if v["status"] != "COMPLETE":
        return None
    return dict(price=v["price"],upside=v["upside"],periods=len(v["assumptions"]["consensus"]),
                bear=v["scenarios"]["BAJISTA"]["price"],bull=v["scenarios"]["ALCISTA"]["price"])


def thesis(valuation,params,macro,years,price,financial,sector):
    model,_,anchor,limitation = model_for(params,macro,years,price,financial)
    base = valuation["price"]
    scenarios = valuation["scenarios"]
    assumptions = valuation["assumptions"]
    terminal = scenarios["BASE"].get("terminal_share")
    drivers,risks = [],[]
    def driver(title,score,reason):
        drivers.append(dict(title=title,score=score,reason=reason))
    current = years[0]["values"]
    prior = years[1]["values"] if len(years)>1 and adjacent(years[0]["period_end"],years[1]["period_end"]) else {}
    numerator,denominator = ("net_income","common_equity") if financial else ("ebit","revenue")
    if all(row.get(numerator) is not None and (row.get(denominator) or 0)>0 for row in (current,prior)):
        a,b = [row[numerator]/row[denominator] for row in (current,prior)]
        driver("ROE de cierre" if financial else "Margen operativo",int(a-b>.01)-int(a-b<-.01),
               f"Del {b:.1%} al {a:.1%} en un año. Umbral de cambio de 1 punto porcentual.")
        risks.append(f"Revisar si el próximo dato anual cae por debajo del {a-.01:.1%} de "+("ROE." if financial else "margen operativo."))
    if not financial:
        cash_rows = [y["values"] for y in years[:3] if all(y["values"].get(k) is not None for k in ("net_income","cfo","capex"))]
        profit = sum(r["net_income"] for r in cash_rows)
        if len(cash_rows)>=2 and profit>0:
            cash = sum(r["cfo"]-abs(r["capex"]) for r in cash_rows)/profit
            driver("Conversión de beneficios",int(cash>=1)-int(cash<.7),
                   f"Flujo libre agregado sobre beneficio de {len(cash_rows)} ejercicios del {cash:.1%}. Favorable desde 100%, débil por debajo de 70%.")
        if current.get("ebitda") and current["ebitda"]>0:
            leverage = assumptions["net_debt"]/current["ebitda"]
            driver("Flexibilidad financiera",int(leverage<0)-int(leverage>3),
                   f"Deuda neta de {leverage:.2f} veces EBITDA. Se premia la caja neta y se penaliza superar 3 veces.")
    if terminal is not None and terminal>.75:
        risks.append(f"El terminal explica el {terminal:.1%} del valor de empresa. Revisar crecimiento perpetuo y reinversión.")
    if assumptions.get("terminal_roic_basis")=="CAPPED_MEDIAN_60":
        risks.append("Se limita cada ROIC histórico al 60% antes de tomar la mediana. Un capital contable bajo puede inflar el ratio.")
    if not drivers:
        risks.append("Sin comparativas suficientes para inclinar los escenarios.")
    # Each judgement transfers five percentage points between tails, never more than 15.
    tilt = sum(d["score"] for d in drivers)*.05
    weights = {"BAJISTA":.25-tilt,"BASE":.50,"ALCISTA":.25+tilt}
    opinion = sum(w*scenarios[key]["price"] for key,w in weights.items())
    combined = .7*base+.3*opinion
    def reprice(rate):
        if not .02<=rate<=.5 or (not financial and rate<model.terminal_growth+.01):
            return None
        return value_equity(years,price,current["shares_outstanding"],
            replace(model,discount_rate=rate,discount_mode="SCENARIO"),financial=financial,
            sector_key=sector,robust_roic=True).get("price")
    stress = reprice(model.discount_rate+.01)
    curve = macro["curve"]
    readout = []
    if curve and curve["slope_bp"] is not None:
        slope = curve["slope_bp"]
        readout.append(f"El tramo de 2 a 10 años tiene una pendiente de {slope:+.0f} pb. "+
            ("La financiación corta cuesta más en la curva de referencia." if slope<0 else "La curva exige más rendimiento a largo plazo." if slope>0 else "Curva plana."))
    if curve and curve["move_bp"] is not None:
        readout.append(f"El tipo a 10 años varió {curve['move_bp']:+.0f} pb desde el {curve['prior_date']}. "+
                       "Una subida presiona el valor presente si se traslada al descuento.")
    inflation = next((r for r in macro["indicators"] if r["series_id"] in (7,8)),None)
    if inflation and not financial:
        readout.append(f"Inflación interanual del {inflation['value']:.1%} frente al crecimiento nominal perpetuo supuesto del {model.terminal_growth:.1%}. "
                       "Comparar la evolución de precios de venta y costes en el próximo cierre.")
    readout.append("Vigilar el coste de depósitos y la morosidad al cambiar los tipos." if financial else
        "La divisa de valoración determina la curva. La exposición geográfica de ventas puede ser distinta.")
    if stress is not None and stress<price<=combined:
        risks.append("La tesis conjunta pierde su margen frente al mercado bajo el estrés de tipos.")
    result = dict(objective=base,subjective=opinion,combined=combined,combined_upside=combined/price-1,
        weights=weights,objective_weight=.7,drivers=drivers,risks=risks,readout=readout,
        rate=model.discount_rate,anchor_rate=anchor.discount_rate if anchor else None,
        anchor_price=reprice(anchor.discount_rate) if anchor else None,anchor_limitation=limitation,
        stress_price=stress,relief_price=reprice(model.discount_rate-.01),terminal_share=terminal)
    if "consensus" in assumptions:
        periods = assumptions["consensus"]
        historical = base
        if periods:
            historical = value_equity([years[0] | {"consensus":[]}, *years[1:]],price,current["shares_outstanding"],
                model,financial=financial,sector_key=sector,robust_roic=True)["price"]
        result.update(historical_price=historical, consensus=periods)
    return result
