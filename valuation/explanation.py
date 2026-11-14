"""Numerical valuation diagnosis, not a generated investment opinion.

Every driver comes from the captured model or a canonical counterfactual. No
price is moved merely to make an upside positive, and missing business options
are recorded as missing evidence rather than filled with arbitrary cash flows.
"""
from dataclasses import replace
import math
import numpy as np
from scipy.optimize import brentq

from valuation.engine import value_model
from valuation.input_loader import context_from_payload
from valuation.models import Scenario
from valuation.serialization import jsonable


def _root(objective,low,high):
    """Finite-range root result; do not call an unbracketed guess 'implied'."""
    try:
        a,b=objective(low),objective(high)
        if not np.isfinite([a,b]).all():raise ValueError("Nonfinite endpoints")
        if abs(a)<1e-9:return dict(status="SOLVED",value=float(low),search_range=[low,high])
        if abs(b)<1e-9:return dict(status="SOLVED",value=float(high),search_range=[low,high])
        if a*b>0:return dict(status="NO_ROOT_IN_RANGE",value=None,search_range=[low,high])
        value=float(brentq(objective,low,high,xtol=1e-10))
        return dict(status="SOLVED",value=value,search_range=[low,high],reconciliation_error=float(objective(value)))
    except (ValueError,OverflowError,FloatingPointError) as exc:
        return dict(status="INVALID_DOMAIN",value=None,search_range=[low,high],reason=str(exc))


def build_valuation_explanation(result):
    data=result.get("snapshot",{}).get("data",{})
    fundamentals=data.get("fundamentals",{})
    metrics=result.get("layers",{}).get("2",{}).get("metrics",{})
    coverage=dict(consensus_years_used=data.get("forecast_basis",{}).get("consensus_years_used",0),
        fiscal_period=fundamentals.get("fiscal_period"),forecast_basis=data.get("forecast_basis",{}),
        valuation_timing=data.get("valuation_timing",{}),quote_quality=data.get("quote_quality",{}),
        skipped_layers=[dict(layer=k,name=v.get("name"),status=v.get("status"),reason="; ".join(v.get("warnings",[])))
                        for k,v in result.get("layers",{}).items() if v.get("status")!="OK"],
        missing_sources=[s for s in result.get("sources",[]) if s.get("status") not in {"OK","PASS","OBSERVED"}],
        note="Availability of data/methods, not a probability of an accurate recommendation")
    if "residual_income" in metrics:
        ri=metrics["residual_income"];market=result.get("price")
        drivers=[dict(id="book_value",label="Valor contable por acción",value=ri["book_value_per_share"],unit="price",detail="Equity común reportado / acciones de la base declarada"),
            dict(id="roe",label="ROE inicial",value=ri["roe"],unit="fraction",detail="NI común / equity común medio; converge a Ke"),
            dict(id="ke",label="Coste de equity",value=ri["ke"],unit="fraction",detail="CAPM de L3; no WACC industrial"),
            dict(id="payout",label="Payout sostenible",value=ri["payout"],unit="fraction",detail="No se extrapola un pago superior al beneficio sin financiación"),
            dict(id="residual_value",label="PV exceso de rentabilidad",value=ri["target_price"]-ri["book_value_per_share"],unit="price",detail="Suma del residual income descontado; terminal de exceso cero")]
        return jsonable(dict(status="RESIDUAL_INCOME",drivers=drivers,coverage=coverage,implied_assumptions=[],
            model_risks=[dict(id="ri_fade",label="Convergencia de ROE",severity="REVIEW",detail="La duración del exceso de ROE y su convergencia a Ke son supuestos del analista, no hechos futuros.")],
            model_base_price=ri["target_price"],market_price=market,
            summary="El valor resulta del book value más el exceso de ROE sobre Ke; no se utiliza FCFF para valorar una entidad financiera.",
            fcff_projection=[],bridge_components=[]))
    cases=metrics.get("scenarios",{})
    if not cases or "base" not in cases:
        return dict(status="UNAVAILABLE",drivers=[],implied_assumptions=[],coverage=coverage,model_risks=[],fcff_projection=[],bridge_components=[],
                    summary="No hay modelo fundamental completo para atribuir el precio; no se inventa una explicación de upside.")
    ctx=context_from_payload(result)
    m=replace(ctx.assumptions,scenario=Scenario.BASE,wacc_override=metrics["wacc"])
    base=value_model(m)
    market=m.market_price;n=m.years()
    forecast=data.get("forecast_basis",{})
    normalization=forecast.get("terminal_normalization",{})
    projected_cagr=float((base.revenue[-1]/m.revenue0)**(1/n)-1)
    terminal_margin=float(base.ebit[-1]/base.revenue[-1])
    terminal_reinvestment=base.terminal_components["reinvestment"]
    terminal_reinvestment_rate=terminal_reinvestment/base.terminal_components["nopat"] if base.terminal_components["nopat"]!=0 else None
    terminal_share=base.pv_tv/base.ev if base.ev!=0 else None
    drivers=[dict(id="revenue_cagr",label="Crecimiento compuesto de ingresos",value=projected_cagr,unit="fraction",detail=f"Del ingreso FY base al año {n}; {forecast.get('consensus_years_used',0)} años de consenso consecutivo"),
        dict(id="terminal_margin",label="Margen EBIT final",value=terminal_margin,unit="fraction",detail=normalization.get("margin_policy","Supuesto de margen del último periodo proyectado")),
        dict(id="terminal_reinvestment",label="Reinversión / NOPAT terminal",value=terminal_reinvestment_rate,unit="fraction",detail="(Capex − D&A + ΔNWC) / NOPAT del primer año estable; ΔNWC = g × saldo NWC final"),
        dict(id="wacc",label="WACC nominal",value=base.wacc,unit="fraction",detail="Descuento anual efectivo compartido de L3"),
        dict(id="terminal_growth",label="Crecimiento terminal",value=m.g_terminal,unit="fraction",detail="Supuesto perpetuo, no previsión calibrada ni tasa histórica trimestral"),
        dict(id="terminal_share",label="Peso del terminal en EV",value=terminal_share,unit="fraction",detail="PV terminal / EV; aumenta la dependencia de g, WACC y normalización"),
        dict(id="equity_bridge",label="Bridge neto por acción",value=(base.equity_value-base.ev)/base.diluted_shares,unit="price",detail="Caja, deuda, activos no operativos, minorías, pensiones y NOL; no contabilizados dos veces")]
    b=metrics["bridge"];shares=base.diluted_shares
    components=[("pv_explicit","PV FCFF explícitos",float(base.pv_fcff.sum())),("pv_terminal","PV terminal",base.pv_tv),
        ("cash","Caja y equivalentes",b["cash"]),("debt","Deuda bruta",-b["debt"]),("leases","Leases adicionales",-b["leases"]),
        ("pension","Pensiones",-b["pension"]),("minorities","Minoritarios",-b["minorities"]),
        ("associates","Asociadas",b["associates"]),("non_operating","Activos no operativos",b.get("non_operating_assets",0.)),("nol","PV NOL",b["nol_pv"])]
    bridge_components=[dict(id=k,label=label,value=float(value),per_share=float(value/shares),unit="currency",currency=m.currency) for k,label,value in components]
    rows=[]
    growth=m.pad(m.growth,.03)
    for i in range(n):
        rows.append(dict(year=i+1,revenue=float(base.revenue[i]),growth=growth[i],operating_margin=float(base.ebit[i]/base.revenue[i]),
            ebit=float(base.ebit[i]),cash_operating_tax=float(max(base.ebit[i],0)*m.tax_rate),nopat=float(base.nopat[i]),
            depreciation=float(base.da[i]),capex=float(base.capex[i]),nwc=float(base.nwc[i]),delta_nwc=float(base.delta_nwc[i]),
            fcff=float(base.fcff[i]),pv_fcff=float(base.pv_fcff[i]),discount_exponent=float(base.discount_exponents[i]),
            forecast_basis=(forecast.get("years",[])+[{}]*n)[i]))
    sensitivities=result.get("valuation_robustness",{}).get("sensitivities",[])
    implied=[]
    for record in result.get("valuation_robustness",{}).get("reverse_dcf",[]):
        implied.append(dict(id="parallel_"+record["driver"],label="Cambio paralelo de "+("crecimiento" if record["driver"]=="growth" else "margen EBIT"),
            status=record["status"],value=record.get("annual_parallel_shift"),unit="fraction",search_range=record.get("search_range"),
            detail="Desplazamiento en cada año requerido para igualar cotización, manteniendo los demás inputs. No es una probabilidad ni una previsión."))
    lower=max(m.g_terminal+.001,0.)
    implied.append(dict(id="discount_rate",label="WACC que igualaría el mercado",unit="fraction",
        detail="Flujos operativos constantes; el NOL se redesconta. Solución dentro del rango declarado, sin inferir que ese WACC sea defendible.",
        **_root(lambda rate:value_model(replace(m,wacc_override=rate)).target_price-market,lower,max(.5,lower+.01))))
    implied.append(dict(id="terminal_growth",label="g que igualaría el mercado",unit="fraction",
        detail="Resto de hipótesis constante. Cercanía a WACC implica un terminal muy sensible, no una expectativa respaldada.",
        **_root(lambda g:value_model(replace(m,g_terminal=g)).target_price-market,-.05,min(.10,base.wacc-.001))))
    risks=[]
    def risk(key,label,detail,severity="REVIEW",value=None):risks.append(dict(id=key,label=label,detail=detail,severity=severity,value=value))
    if terminal_share is not None and terminal_share>.75:risk("terminal_dependence","Dependencia del terminal","Más del 75% del EV procede de un periodo perpetuo condicionado a supuestos de reinversión y rentabilidad.",value=terminal_share)
    if (base.fcff<0).any():risk("negative_fcff","FCFF negativo en la proyección","Puede corresponder a inversión y/o pérdidas. No se transforma automáticamente en un beneficio futuro; revisar recuperación, financiación y caja.",value=int((base.fcff<0).sum()))
    if base.terminal_fcff<=0:risk("negative_terminal","Terminal con FCFF no positivo","El flujo normalizado n+1 no sostiene una perpetuidad positiva. Un negocio en pérdidas o inversión puede requerir una fase de transición adicional; un terminal negativo no es un precio negociable negativo.","HIGH",base.terminal_fcff)
    if forecast.get("consensus_years_used",0)==0:risk("no_consensus","Sin consenso consecutivo utilizable","La trayectoria parte del histórico y termina en un supuesto; no captura automáticamente nuevas líneas de negocio ni crecimiento de consenso.")
    if normalization.get("historical_margin_median",0)<0 and terminal_margin>=0:risk("profitability_transition","Cambio de régimen de rentabilidad","El histórico con pérdidas y el margen de consenso positivo describen regímenes distintos; se conserva explícitamente el ancla elegida en lugar de revertirla de forma oculta.")
    if m.nol_balance<=0 and (base.ebit<0).any():risk("tax_losses","Pérdidas fiscales futuras no valoradas","El modelo no infiere automáticamente su elegibilidad, caducidad o compensación jurisdiccional. No se trata una pérdida contable como crédito fiscal inmediato.")
    if data.get("valuation_timing"):risk("timing","Calendario y fecha de valoración",data["valuation_timing"].get("note") or "Los FY completos no se prorratean de forma inventada; revisar la fecha y calendario del modelo frente a la cotización.")
    risk("business_scope","Opcionalidad y negocios nuevos","La valoración solo incluye los ingresos, márgenes y reinversión declarados. Nuevos negocios, patentes o proyectos requieren evidencia y escenarios explícitos; no se añaden importes para justificar la cotización.")
    if base.equity_value<0:risk("equity_shortfall","Capital residual negativo","EV menos compromisos y ajustes da un déficit. No se interpreta como un precio de mercado por debajo de cero ni se oculta el déficit forzando una tesis alcista.","HIGH",base.equity_value)
    gap=base.target_price/market-1
    summary=("Con los flujos y supuestos declarados, el caso base queda "+("por debajo" if gap<0 else "por encima")+
        f" de la cotización ({gap:+.1%}). La diferencia depende del crecimiento, margen, reinversión, WACC y terminal; no prueba por sí sola que el mercado esté equivocado.")
    return jsonable(dict(status="DCF_AVAILABLE",market_price=market,model_base_price=base.target_price,
        model_weighted_price=metrics.get("scenario_weighted_price"),base_upside=gap,summary=summary,drivers=drivers,
        implied_assumptions=implied,coverage=coverage,model_risks=risks,fcff_projection=rows,bridge_components=bridge_components,
        sensitivities=sensitivities,terminal_policy=metrics.get("terminal_policy"),bridge_reconciliation_error=float(sum(c["per_share"] for c in bridge_components)-base.target_price),
        formulas=[dict(id="EQ01",label="NOPAT",expression="EBIT − max(EBIT, 0) × tax"),
            dict(id="EQ02",label="FCFF",expression="NOPAT + D&A − Capex − ΔNWC"),
            dict(id="EQ03",label="FCFF terminal normalizado",expression="FCFF_(n+1) = (NOPAT_n + D&A_n − Capex_n) × (1+g) − NWC_n × g"),
            dict(id="EQ04",label="Terminal",expression="FCFF_(n+1) / (WACC − g); WACC > g"),
            dict(id="EQ05",label="Enterprise Value",expression="Σ FCFF_t / (1 + WACC)^t + PV(Terminal)"),
            dict(id="EQ06",label="Equity por acción",expression="(EV − deuda − leases − pensiones − minorías + caja + asociadas + activos no operativos + PV NOL) / acciones diluidas")],
        qualification="Diagnóstico numérico del snapshot; no opinión subjetiva generada, precio objetivo garantizado ni probabilidad de acertar."))
