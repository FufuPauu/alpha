"""Online company workflow: Yahoo prices + annual accounts, SEC reconciliation."""
from dataclasses import replace
from datetime import datetime, timezone
from config.valuation import ValuationConfig
from data.fetcher import assumptions_from_snapshot,np_linspace
from data.free_sources import PublicDataClient
from financial_core.accounting import financial_diagnostics
from layers.contracts import AnalysisContext


def company_context(ticker: str, config: ValuationConfig | None = None, *, risk_free_rate=None,
                    cost_of_debt=None, refresh=False, verify_sec=True, cik=None,
                    financial_hub_url=None, financial_hub_price=False,years=8,simulation_method="auto",progress=None,forecast_overrides=None,erp_mode='manual',erp_country=None) -> AnalysisContext:
    cfg = config or ValuationConfig()
    from data.company_data import load_company_data
    snap = load_company_data(ticker,refresh=refresh,progress=progress)
    if snap.status == "ERROR":
        raise ValueError("No hay cotización/fundamentales utilizables: "+"; ".join(snap.warnings))
    if snap.status == "PARTIAL":
        raise ValueError("Hay observaciones de mercado pero no estados anuales utilizables; no se emite valoración empresarial")
    public, sources = PublicDataClient(), list(snap.data.get("sources",[]))
    data = dict(snap.data)
    notes = list(snap.warnings)
    currency = data.get("currency")
    official=None
    if verify_sec:
        try:
            official=public.company(ticker,cik=cik)
            from data.statement_enrichment import extend_history
            audit=extend_history(data,official)
            sources.append(dict(id='SEC_HISTORY',source=official['source'],status=audit['status'],added_periods=audit['added_periods']))
        except Exception as exc:
            code=getattr(getattr(exc,'response',None),'status_code',None)
            data['historical_enrichment']=dict(status='UNAVAILABLE',reason=('HTTP '+str(code)) if code else type(exc).__name__,retry_at=getattr(exc,'retry_at',None))
    from data.equity_premium import resolve_premium
    if erp_mode not in {'manual','documented'}:raise ValueError('ERP mode must be manual or documented')
    premium=resolve_premium(data,manual=cfg.equity_risk_premium if erp_mode=='manual' else None,country=erp_country,refresh=refresh)
    cfg=replace(cfg,equity_risk_premium=premium['mature_erp'])
    data['equity_premium_input']=premium
    sources.append(dict(id='ERP',status='OK',source=premium['source'],date=premium.get('publication_date'),retrieved_at=premium.get('retrieved_at'),methodology=premium['method']+'; country='+str(premium.get('country'))))
    if risk_free_rate is None:
        rf = public.risk_free(currency)
        risk_free_rate = rf["rate"]
    else:
        rf = dict(rate=risk_free_rate, currency=currency, source="Analyst input", date=datetime.now(timezone.utc).date().isoformat())
    data["risk_free_input"] = rf
    if progress:progress("Construyendo supuestos con cuentas anuales y tipos de la misma divisa")
    model, assumptions_notes = assumptions_from_snapshot(snap, erp=cfg.equity_risk_premium, risk_free_rate=risk_free_rate, cost_of_debt=cost_of_debt)
    model=replace(model,country_risk_premium=premium['country_risk_premium'])
    from data.forecast_inputs import annual_forecasts
    if not data.get("fundamentals",{}).get("report_type") in {"banking","insurance"}:
        model=annual_forecasts(model,data,years,overrides=forecast_overrides)
    else:
        model=replace(model,n_years=years,growth=np_linspace(model.growth[0],model.g_terminal,years),ebit_margin=[0.]*years)
    from data.capital_benchmarks import capital_contrasts
    data['capital_benchmarks']=capital_contrasts(model,data,refresh=refresh)
    credit=data['capital_benchmarks']['credit']
    if cost_of_debt is None and credit['status']=='CONTRAST' and credit['indicative_kd']>=0:
        model=replace(model,kd=credit['indicative_kd'])
        assumptions_notes=[n for n in assumptions_notes if 'Rf+200bps' not in n]
        assumptions_notes.append('Kd mediante cobertura EBIT/intereses y spread sintetico fechado; no yield observado del emisor.')
        data['cost_of_debt_input']=dict(credit,mode='SYNTHETIC_COVERAGE_PROXY',rate=model.kd)
        sector=data['capital_benchmarks']['sector']
        if sector['status']=='CONTRAST':
            from layers.layer_3_cost_capital import capital_inputs
            sector['wacc']=capital_inputs(replace(model,beta_levered=sector['beta_relevered_current'])).calculate()['wacc']
    else:
        data['cost_of_debt_input']=dict(mode='MANUAL' if cost_of_debt is not None else 'UNVALIDATED_FALLBACK',rate=model.kd,
            limitation='Analyst input' if cost_of_debt is not None else 'Rf+200bps: no issuer credit evidence; review required')
    for kind,benchmark in data['capital_benchmarks'].items():
        sources.append(dict(id='CAPITAL_'+kind.upper(),**{k:v for k,v in benchmark.items() if k in {'source','status','publication_date','retrieved_at','reason','limitation'}}))
    if simulation_method=="auto" and data.get("dcf_driver_calibration"):
        cfg=replace(cfg,mc_distribution="historical_bootstrap")
    elif simulation_method in {"normal","student_t","historical_bootstrap"}:
        cfg=replace(cfg,mc_distribution=simulation_method)
    notes.extend(assumptions_notes)
    sources.append(dict(id="RF", **rf, status="OK"))
    comparisons = list(data.get("source_comparisons",[]))
    alignment_issues=[]
    if verify_sec:
        try:
            if progress:progress("Contrastando los cierres publicados con SEC XBRL cuando existe cobertura")
            if official is None:raise ValueError('SEC acquisition unavailable; no duplicate network retry')
            sec = official
            data["sec_statements"] = sec["statements"]
            sources.append(dict(id="SEC", source=sec["source"], status="OK", retrieved_at=sec["retrieved_at"]))
            reported = {r["period"]: r for r in data.get("statements", [])}
            sec_periods={r["period"] for r in sec["statements"]}
            from data.company_data import same_report
            for period in reported:
                if period not in sec_periods:
                    nearest=min(sec_periods,key=lambda p:abs((datetime.fromisoformat(p)-datetime.fromisoformat(period)).days)) if sec_periods else None
                    near=next((r for r in sec["statements"] if r["period"]==nearest),None)
                    if nearest and abs((datetime.fromisoformat(nearest)-datetime.fromisoformat(period)).days)<=7 and not same_report(reported[period],near):
                        alignment_issues.append(dict(reported_period=period,nearest_sec_period=nearest,status="REVIEW",
                            reason="Cierres cercanos pero sin al menos dos importes independientes idénticos: no se declaran equivalentes"))
            for annual in sec["statements"]:
                other = reported.get(annual["period"]) or next((r for r in reported.values() if same_report(r,annual)),None)
                if other is None or other["currency"] != annual["currency"]:
                    continue
                for metric in ("revenue", "net_income", "operating_cashflow", "assets", "capex"):
                    a, b = annual["values"].get(metric), other["values"].get(metric)
                    if a and b:
                        gap = abs(a["value"]-b["value"])/max(abs(a["value"]), 1.)
                        comparisons.append(dict(metric=metric, period=annual["period"],reported_period=other["period"], sec=a["value"], reported=b["value"],reported_source=other.get("source"),
                                                relative_gap=gap, status="PASS" if gap < .02 else "REVIEW", filed=a.get("filed"),
                                                alignment="Exact close" if annual["period"]==other["period"] else "52/53-week alias verified by >=2 identical independent anchors"))
        except Exception as exc:
            status_code=getattr(getattr(exc,"response",None),"status_code",None)
            reason="HTTP "+str(status_code) if status_code is not None else type(exc).__name__
            notes.append("SEC no disponible: "+reason)
            sources.append(dict(id="SEC", status="UNAVAILABLE", reason=reason))
    data["source_comparisons"] = comparisons
    data["period_alignment_issues"]=alignment_issues
    if alignment_issues:
        notes.append("Hay cierres reportados/SEC no conciliados: solo se contrastan fechas exactas o cierres fiscales equivalentes demostrados con al menos dos importes coincidentes.")
        sources.append(dict(id="FISCAL_ALIGNMENT",status="REVIEW",reason=alignment_issues))
    data["sources"] = sources
    data["input_warnings"] = notes
    if financial_hub_url:
        from data.financial_hub import FinancialHubClient, compare_snapshot
        hub = FinancialHubClient().stock(financial_hub_url,refresh=refresh)
        data["financial_hub"] = hub
        comparison = compare_snapshot(data,hub,ticker)
        data["quote_comparisons"] = [comparison]
        sources.append(dict(id="FINANCIAL_HUB",source=hub.get("source"),status=hub["status"],retrieved_at=hub.get("retrieved_at"),reason=hub.get("reason", "Página pública, no API oficial")))
        if financial_hub_price:
            from data.company_data import quote_quality
            from data.hub_api import ALIASES
            identity=hub.get("identity",{})
            expected=data.get("identity",{})
            suffix=ticker.upper().rsplit(".",1)[-1]
            mic=ALIASES.get(suffix) or {"NMS":"XNAS","NGM":"XNAS","NCM":"XNAS","NYQ":"XNYS","NASDAQ":"XNAS","NYSE":"XNYS","XNAS":"XNAS","XNYS":"XNYS"}.get(str(data.get("quote_metadata",{}).get("exchange")).upper())
            symbols={ticker.upper(),ticker.upper().rsplit(".",1)[0]} if suffix in ALIASES else {ticker.upper(),ticker.upper().replace("-",".")}
            valid_identity=(hub.get("status")=="OK" and identity.get("symbol") in symbols and hub.get("currency")==data["currency"]
                and mic is not None and hub.get("listing",{}).get("mic")==mic
                and (not expected.get("isin") or expected["isin"]==identity.get("isin"))
                and (not expected.get("listingId") or str(expected["listingId"])==str(identity.get("listingId"))))
            quality_quote=quote_quality(dict(quote_time=hub.get("quote_time")))
            if not valid_identity or quality_quote["status"]!="OBSERVED":
                raise ValueError("No se adopta precio Financial Hub: identidad, mercado, moneda o fecha no verificables")
            old_price = data["price"]
            data["original_yahoo_quote"] = dict(price=old_price,quote_metadata=data.get("quote_metadata",{}))
            data["price"] = hub["price"]
            data["quote_metadata"] = dict(source="Financial Hub public page",exchange=hub["listing"].get("mic"),
                delayed=bool(hub["listing"].get("feedDelaySeconds",0)),quote_time=datetime.fromisoformat(hub["quote_time"].replace("Z","+00:00")).timestamp())
            model = replace(model,market_price=hub["price"],equity_value_market=model.equity_value_market*hub["price"]/old_price)
            data["fundamentals"]["market_cap"]=model.equity_value_market
            data["quote_quality"]=quality_quote
            notes.append("Se adopta la última cotización observada de Financial Hub por elección explícita; identidad, mercado y moneda coinciden. Capitalización usada en WACC reescalada. El contraste entre proveedores conserva sus restricciones temporales.")
        if comparison["status"] != "PASS":
            notes.append("Contraste Financial Hub: "+comparison["reason"])
    data["diagnostics"] = financial_diagnostics(data.get("statements", []), model.equity_value_market,
                                               industrial=bool(data.get("public_manufacturer_verified")),
                                               financial=data.get('fundamentals',{}).get('report_type') in {'banking','insurance'})
    # A disagreement reduces reliability; no data source is overwritten silently.
    quality = snap.confidence*.8*(.7 if any(r["status"] == "REVIEW" for r in comparisons) else 1.)*(.75 if alignment_issues else 1.)
    if any(r["status"] == "REVIEW" for r in data.get("quote_comparisons", [])):
        quality *= .8
    source=snap.source+"; SEC / Treasury / ECB when available"+("; Financial Hub public snapshot" if financial_hub_url else "")
    return AnalysisContext(model, cfg, data=data, source=source,
                           observed_at=snap.observed_at, data_quality=quality)
