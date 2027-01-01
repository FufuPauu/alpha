"""Bounded contextual screens and independent value-trap vetoes, not trade quotas."""
from math import isfinite
from datetime import datetime

VERSION="bounded-context-policy-2"
BANDS={
    "VALUE":{"min_margin_of_safety":(.20,.45),"max_price_earnings":(10.,25.),"min_roiic_5y":(.04,.10),
        "min_fcf_conversion":(.80,1.30),"min_cfo_margin":(.015,.06),"min_operating_margin":(.02,.10)},
    "SMALL_MID":{"min_upside":(.15,.35),"max_price_earnings":(18.,32.),"min_cfo_margin":(.035,.08),"min_operating_margin":(.03,.09)},
    "LARGE_DIP":{"min_upside":(.12,.30),"max_price_earnings":(22.,35.),"min_operating_margin":(.04,.10),
        "min_peak_to_last":(.15,.28),"max_peak_to_last":(.40,.55)},
}
EXTRA_QUALITY_RELIEF = {"min_margin_of_safety":.015,"max_price_earnings":1.0,"min_roiic_5y":.005,
    "min_fcf_conversion":.065,"min_cfo_margin":.005,"min_operating_margin":.005,
    "min_upside":.015,"min_peak_to_last":.01}


def _number(value):
    return isinstance(value,(int,float)) and isfinite(value)


def value_trap_assessment(snapshot):
    m=snapshot.get("metrics") or {};hard=[];warnings=[]
    rows=sorted((r for r in snapshot.get("annual",[]) if r.get("period_end") and
        str(r["period_end"])<=snapshot["as_of"][:10]),key=lambda r:r["period_end"],reverse=True)
    annual=[r.get("values") or {} for r in rows[:3]]
    debt=m.get("net_debt_to_ebitda");interest=m.get("interest_coverage")
    financial=(snapshot.get("valuation") or {}).get("method")=="RESIDUAL_INCOME"
    if not financial and _number(debt) and debt>5 and _number(interest) and interest<1.5:
        hard.append("REFINANCING_AND_INTEREST_COVERAGE_TRAP")
    cash=[v["cfo"]-v["capex"] for v in annual if _number(v.get("cfo")) and _number(v.get("capex"))]
    if not financial and len(cash)>=2 and all(v<0 for v in cash[:2]) and (m.get("net_income") or 0)>0:
        hard.append("PERSISTENT_EARNINGS_WITHOUT_FREE_CASH")
    growth=m.get("revenue_growth");margin=m.get("operating_margin")
    if (_number(growth) and growth<-.20 and _number(margin) and margin<0 and
            _number(debt) and debt>3):hard.append("DECLINING_REVENUE_MARGIN_AND_LEVERAGE")
    if snapshot.get("information_audit",{}).get("blocking"):hard.append("SOURCE_INTEGRITY_TRAP")
    if snapshot.get("controls",{}).get("balance")=="CONFLICT":hard.append("ACCOUNTING_RECONCILIATION_TRAP")
    if _number(debt) and debt>3:warnings.append("HIGH_REFINANCING_SENSITIVITY")
    if _number(growth) and growth<-.10:warnings.append("REVENUE_DETERIORATION")
    roic=m.get("roic");cfo=m.get("cfo_margin");conversion=m.get("fcf_conversion")
    quality=sum([_number(roic) and roic>=.12,_number(cfo) and cfo>=.08,
        _number(conversion) and conversion>=.90,_number(debt) and debt<=2,
        _number(interest) and interest>=4])
    # Missing evidence cannot act as evidence of safety or license relaxation.
    relaxation=bool(not hard and not warnings and quality>=3 and len(cash)>=2 and min(cash[:2])>0)
    return dict(status="VETO" if hard else "CAUTION" if warnings else "NO_OBSERVED_TRAP",vetoes=hard,warnings=warnings,
        quality_observations=quality,comparable_cash_years=len(cash),relaxation_supported=relaxation,
        interpretation="Cribado de trampas observables; no certifica ausencia de fraude o de deterioro futuro")


def contextual_thresholds(snapshot,strategy,config,filters):
    trap=value_trap_assessment(snapshot)
    uncertainty=(snapshot.get("valuation",{}).get("uncertainty") or {}).get("relative_interval_width")
    proxy=(snapshot.get("valuation",{}).get("uncertainty") or {}).get("below_market")
    uncertainty=float(uncertainty) if _number(uncertainty) else .25+max(0,min(.75,proxy)) if _number(proxy) else .60
    sector=(snapshot.get("research_scope") or {}).get("sector_key","GENERAL")
    cyclical=sector in {"SEMIS","ENERGY","MINING","CHEMICALS","AUTO","TRANSPORT","INDUSTRIAL"}
    macro=snapshot.get("macro_context") or {}
    macro_ok=False
    if macro.get("point_in_time_verified") and macro.get("available_at"):
        try:
            at=datetime.fromisoformat(macro["available_at"]);cutoff=datetime.fromisoformat(snapshot["as_of"])
            macro_ok=bool(at.tzinfo and cutoff.tzinfo and at<=cutoff)
        except (ValueError,TypeError):pass
    pressure=float(macro.get("risk_pressure",0)) if macro_ok and _number(macro.get("risk_pressure")) else 0.
    pressure=max(0,min(1,pressure))
    stress=min(1,max(0,(uncertainty-.25)/.75)+.20*cyclical+.25*pressure+.20*bool(trap["warnings"]))
    quality=min(1,trap["quality_observations"]/5) if trap["relaxation_supported"] else 0.
    out=dict(config);changes=[]
    enabled=filters.get("adaptive_thresholds",True)
    if enabled:
        for field,(low,high) in BANDS[strategy].items():
            old=config.get(field)
            if not _number(old):continue
            # User-provided bands may narrow the expert domain, never enlarge it.
            user_bounds=filters.get("adaptive_bounds") or {}
            requested=(user_bounds.get(strategy) or {}).get(field,user_bounds.get(field))
            if requested is not None:
                if (not isinstance(requested,(list,tuple)) or len(requested)!=2 or
                    not all(_number(v) for v in requested) or requested[0]>requested[1]):
                    raise ValueError("Horquilla adaptativa inválida: "+field)
                low,high=max(low,requested[0]),min(high,requested[1])
                if low>high:raise ValueError("Horquilla fuera del dominio permitido: "+field)
            anchor=max(low,min(high,float(old)))
            span=high-low
            extra=min(EXTRA_QUALITY_RELIEF.get(field,0.),.20*span*quality)*(1-stress)**2
            value=anchor+(span*(.50*stress-.25*quality)-extra)*(1 if field.startswith("min_") else -1)
            # Relaxation is conditional on positive multi-year cash and quality.
            if not trap["relaxation_supported"]:
                value=max(anchor,value) if field.startswith("min_") else min(anchor,value)
            value=max(low,min(high,value))
            out[field]=value
            changes.append(dict(field=field,baseline=old,anchor=anchor,effective=value,band=[low,high],extra_quality_relief=extra,
                baseline_outside_band=not low<=old<=high))
    return out,dict(version=VERSION,mode="BOUNDED_CONTEXTUAL" if enabled else "FIXED_REQUESTED",
        changes=changes,stress=stress,quality=quality,sector=sector,macro_used=macro_ok,
        value_trap=trap,validation="EXPERT_BANDS_PENDING_LONG_HISTORICAL_VALIDATION",
        trade_count_used=False,interpretation="Umbrales por contexto y evidencia; nunca se mueven por llevar tiempo sin comprar")
