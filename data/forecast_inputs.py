"""Forecast starting points derived from aligned annual accounts and dated estimates."""
from dataclasses import replace
from datetime import datetime,timezone
import re
import numpy as np


def annual_forecasts(model,data,years,overrides=None):
    if not isinstance(years,int) or not 2<=years<=15:raise ValueError("Forecast horizon must be 2..15 annual periods")
    supplied=data.get("forecast_overrides",{}) if overrides is None else overrides
    if not isinstance(supplied,dict):raise ValueError("Forecast overrides must be a mapping")
    allowed={"terminal_operating_margin","terminal_da_pct","terminal_capex_pct","terminal_nwc_pct"}
    if set(supplied)-allowed:raise ValueError("Unknown forecast overrides: "+", ".join(sorted(set(supplied)-allowed)))
    supplied={k:float(v) for k,v in supplied.items() if v is not None}
    if any(not np.isfinite(v) for v in supplied.values()):raise ValueError("Forecast overrides must be finite")
    if "terminal_operating_margin" in supplied and not -1<=supplied["terminal_operating_margin"]<=1:
        raise ValueError("Analyst terminal operating margin must be in [-1,1]")
    if any(not 0<=supplied[k]<=5 for k in ("terminal_da_pct","terminal_capex_pct") if k in supplied):
        raise ValueError("Analyst D&A/Capex ratios must be in [0,5]")
    if "terminal_nwc_pct" in supplied and not -5<=supplied["terminal_nwc_pct"]<=5:
        raise ValueError("Analyst NWC ratio must be in [-5,5]")
    rows=sorted(data.get("statements",[]),key=lambda r:r.get("period",""),reverse=True)
    def get(row,key):return row.get("values",{}).get(key,{}).get("value")
    valid=[r for r in rows if isinstance(get(r,"revenue"),(int,float)) and np.isfinite(get(r,"revenue")) and get(r,"revenue")>0 and r.get("currency")==model.currency and r.get('period','9999')<=datetime.now(timezone.utc).date().isoformat()]
    if len({r['period'] for r in valid})!=len(valid):raise ValueError('Forecast: cierres FY duplicados; concilia revisiones antes de proyectar')
    if valid and not np.isclose(get(valid[0],'revenue'),model.revenue0,rtol=1e-6,atol=.01):
        raise ValueError('Forecast: ingresos iniciales no concilian con el último FY de la misma divisa/unidad')
    consecutive=lambda newer,older:330<=(datetime.fromisoformat(newer["period"])-datetime.fromisoformat(older["period"])).days<=380
    cohort=[]
    for r in valid:
        if cohort and not consecutive(cohort[-1],r):break
        cohort.append(r)
    valid=cohort
    growth=[get(a,"revenue")/get(b,"revenue")-1 for a,b in zip(valid,valid[1:]) if consecutive(a,b)]
    initial=float(np.median(growth[:3])) if growth else model.growth[0]
    path=np.linspace(initial,model.g_terminal,years).tolist()
    margins=[get(r,"ebit")/get(r,"revenue") for r in valid[:5] if get(r,"ebit") is not None]
    historical_margin=float(np.median(margins)) if margins else model.ebit_margin[-1]
    margin_end=supplied.get("terminal_operating_margin",historical_margin)
    margin_policy="Explicit analyst final-period margin" if "terminal_operating_margin" in supplied else "Historical operating-margin median; no forward margin consensus"
    margin_path=np.linspace(model.ebit_margin[0],margin_end,years).tolist()
    details=[dict(year=i+1,growth_basis="Annual reported growth median, fading to terminal assumption",margin_basis="Latest operating margin fading to "+margin_policy.lower()) for i in range(years)]
    estimates=data.get("consensus_estimates") or {}
    fields={r.get("code"):r for r in estimates.get("fields",[]) if r.get("unit")=="money"} if estimates.get("currency")==model.currency else {}
    today=datetime.now(timezone.utc).date().isoformat()
    anchor=valid[0] if valid else {}
    label=re.search(r"(?:19|20)\d{2}",str(anchor.get("fiscal_label") or ""))
    fiscal=int(label[0] if label else anchor["period"][:4]) if anchor else datetime.now().year
    rejected_estimates=[]
    def forecast(code,year):
        row=fields.get(code,{})
        eligible=[]
        for point in row.get("points",[]):
            match=re.search(r'(?:19|20)\d{2}',str(point.get('fiscalLabel','')))
            if match and int(match[0])==year and point.get("isReported") is False and (point.get("estCount") or 0)>=3:
                try:
                    age=(datetime.now(timezone.utc).date()-datetime.fromisoformat(str(point['estimateDate'])[:10]).date()).days
                    if not 0<=age<=180:raise ValueError('stale/future estimate')
                except (ValueError,KeyError,TypeError):
                    rejected_estimates.append(dict(code=code,year=year,reason='MISSING_STALE_OR_FUTURE_ESTIMATE_DATE'));continue
                value=point.get("estMedian") if point.get("estMedian") is not None else point.get("estAvg")
                if isinstance(value,(int,float)) and not isinstance(value,bool) and np.isfinite(value):eligible.append((value,point))
        if not eligible:return None,None
        eligible.sort(key=lambda p:str(p[1]['estimateDate']),reverse=True)
        latest=[p for p in eligible if p[1]['estimateDate']==eligible[0][1]['estimateDate']]
        if len(latest)>1 and any(not np.isclose(v,latest[0][0],rtol=.01,atol=.01) for v,_ in latest):
            rejected_estimates.append(dict(code=code,year=year,reason='CONFLICTING_SAME_DATE_ESTIMATES'));return None,None
        return eligible[0]
    revenue,known=model.revenue0,0
    reinvestment_estimates={};last_margin_estimate=None
    for i in range(years):
        expected,record=forecast("revenue",fiscal+i+1)
        if expected is None:expected,record=forecast("total_revenue",fiscal+i+1)
        if expected is None or expected<=0:break
        if i==0:
            implied=expected/revenue-1
            spread=float(np.median(np.abs(np.asarray(growth[:5])-np.median(growth[:5]))))*1.4826 if growth else 0.
            threshold=max(.30,3*spread)
            if abs(implied-initial)>threshold:
                rejected_estimates.append(dict(code='revenue',year=fiscal+1,reason='UNEXPLAINED_YEAR1_DISCONTINUITY',
                    raw_estimate=expected,implied_growth=implied,historical_growth=initial,deviation_limit=threshold,estimate_date=record.get('estimateDate')))
                break  # Preserve the observation; do not silently bridge a unit/perimeter/year jump.
        path[i]=expected/revenue-1
        operating,_=forecast("statement_operating_income",fiscal+i+1)
        if operating is None:operating,_=forecast("ebit",fiscal+i+1)
        if operating is not None:
            margin_path[i]=operating/expected
            details[i]["margin_basis"]="Financial Hub analyst operating profit/EBIT estimate; definition requires analyst review"
            last_margin_estimate=i
        capex,capex_record=forecast("capital_expenditures",fiscal+i+1)
        ebitda,_=forecast("ebitda",fiscal+i+1)
        reinvestment_estimates[i]=dict(capex=abs(capex)/expected if capex is not None else None,
                                      da=(ebitda-operating)/expected if operating is not None and ebitda is not None and ebitda>=operating else None)
        if capex_record:details[i]["capex_basis"]="Financial Hub analyst capex estimate / forecast revenue"
        if reinvestment_estimates[i]["da"] is not None:details[i]["depreciation_basis"]="Financial Hub estimated EBITDA less EBIT / forecast revenue; proxy requires definition review"
        details[i].update(growth_basis="Financial Hub analyst revenue estimates",estimate_date=record.get("estimateDate"),analyst_count=record.get("estCount"))
        revenue=expected;known=i+1
    if known and known<years:
        path[known:]=np.linspace(path[known-1],model.g_terminal,years-known+1)[1:].tolist()
    if last_margin_estimate is not None and "terminal_operating_margin" not in supplied:
        # Do not silently undo a dated analyst profitability forecast by fading
        # back to an obsolete pre-turnaround/pre-IPO accounting regime.
        margin_end=margin_path[last_margin_estimate]
        margin_policy="Last consecutive revenue cohort's dated analyst EBIT margin held after available estimates; assumption, not perpetual consensus"
    if last_margin_estimate is not None and last_margin_estimate<years-1:
        remaining=years-last_margin_estimate-1
        margin_path[last_margin_estimate+1:]=np.linspace(margin_path[last_margin_estimate],margin_end,remaining+1)[1:].tolist()
        for i in range(last_margin_estimate+1,years):details[i]["margin_basis"]=margin_policy
    if "terminal_operating_margin" in supplied:
        margin_path[-1]=margin_end
        details[-1]["margin_basis"]="Explicit analyst final-period margin; supersedes that period's estimate if present"
    def ratios(key,base,override_name):
        values=[abs(get(r,key))/get(r,"revenue") for r in valid[:5] if get(r,key) is not None]
        target=supplied.get(override_name,float(np.median(values)) if values else base)
        return np.linspace(base,target,years).tolist()
    da_path=ratios("depreciation",model.da_pct_sales,"terminal_da_pct")
    capex_path=ratios("capex",model.capex_pct_sales,"terminal_capex_pct")
    terminal_ratios={"da":da_path[-1],"capex":capex_path[-1]}
    for i,record in reinvestment_estimates.items():
        if record["da"] is not None:da_path[i]=record["da"]
        if record["capex"] is not None:capex_path[i]=record["capex"]
    for key,ratio_path in (("da",da_path),("capex",capex_path)):
        known_ratios=[i for i,record in reinvestment_estimates.items() if record[key] is not None]
        if known_ratios and known_ratios[-1]<years-1:
            last=known_ratios[-1];remaining=years-last-1;target=terminal_ratios[key]
            ratio_path[last+1:]=np.linspace(ratio_path[last],target,remaining+1)[1:].tolist()
    for key,path_,override_name in (("da",da_path,"terminal_da_pct"),("capex",capex_path,"terminal_capex_pct")):
        if override_name in supplied:
            path_[-1]=supplied[override_name]
            details[-1][("depreciation_basis" if key=="da" else "capex_basis")]="Explicit analyst final-period ratio; supersedes that period's estimate if present"
    nwc_path=np.linspace(model.nwc_pct_sales,supplied.get("terminal_nwc_pct",model.nwc_pct_sales),years).tolist()
    data["forecast_overrides"]=supplied
    projected=model.revenue0*(1+path[0]);jump=abs(path[0]-initial)
    continuity_status='REVIEW_REQUIRED' if not anchor or any(r['reason']=='UNEXPLAINED_YEAR1_DISCONTINUITY' for r in rejected_estimates) or abs(path[0])>.50 else 'PASS'
    data['forecast_reconciliation']=dict(status=continuity_status,base_period=anchor.get('period'),base_currency=model.currency,
        reported_revenue=get(anchor,'revenue'),model_revenue0=model.revenue0,projected_year1_revenue=projected,
        year1_growth=path[0],historical_growth_reference=initial,year1_deviation=jump,rejected_estimates=rejected_estimates,
        checks=[dict(check='FY_BASE_RECONCILIATION',status='PASS' if anchor else 'UNMEASURED'),
                dict(check='YEAR1_ROLLFORWARD',status='PASS' if np.isclose(projected/model.revenue0-1,path[0]) else 'FAIL'),
                dict(check='YEAR1_ECONOMIC_CONTINUITY',status=continuity_status)],
        definition='FY reportado → Año 1 completo, no TTM ni stub. Consenso >180 días o conflictivo se excluye. Un salto >30 pp frente a tendencia (o 3 MAD robustas) exige puente documentado; no se inventan adquisiciones, FX o demanda.')
    data["forecast_basis"]=dict(years=details,initial_annual_growth=initial,annual_observations=len(valid),consensus_years_used=known,
        terminal_normalization=dict(operating_margin=margin_path[-1],margin_policy=margin_policy,historical_margin_median=historical_margin,
            da_pct=da_path[-1],capex_pct=capex_path[-1],nwc_pct=nwc_path[-1],analyst_overrides=supplied),
        note="Consensus is an estimate. Revenue growth fades to terminal after its last consecutive year. Last available dated EBIT margin anchors the extrapolation unless explicitly overridden; if absent the historical median is an analyst-reviewable fallback. Terminal reinvestment ratios are assumptions, not reported future facts.")
    # Paired annual innovations preserve observed growth/margin dependence.
    paired=[];paired_periods=[]
    ordered=list(reversed(valid))
    for before,current in zip(ordered,ordered[1:]):
        if get(current,"ebit") is not None and consecutive(current,before):
            paired.append([get(current,"revenue")/get(before,"revenue")-1,get(current,"ebit")/get(current,"revenue")])
            paired_periods.append(current["period"])
        else:
            paired=[];paired_periods=[]
    # Remove calibration left by an earlier invocation on this mutable snapshot.
    data.pop('dcf_driver_calibration',None)
    data['dcf_calibration_status']=dict(status='INSUFFICIENT_HISTORY',required_errors=8,warmup_observations=3,
        available_driver_observations=len(paired),method='WALK_FORWARD_TRAILING_MEDIAN_3')
    if len(paired)>=11:
        observations=np.asarray(paired,dtype=float)
        predictions=np.asarray([np.median(observations[i-3:i],axis=0) for i in range(3,len(observations))])
        errors=observations[3:]-predictions
        # Do not silently turn reference-model bias into a change of the analyst's base forecast.
        residuals=errors-errors.mean(axis=0)
        correlation=np.eye(2)
        if (residuals.std(axis=0)>1e-12).all():correlation=np.corrcoef(residuals.T)
        data["dcf_driver_calibration"]=dict(residuals=residuals.tolist(),observations=len(residuals),block_length=2,
            correlation=correlation.tolist(),parameters=["annual_revenue_growth","operating_margin"],
            source="Aligned reported annual statements, current vintage",periods=paired_periods[3:],
            method='WALK_FORWARD_TRAILING_MEDIAN_3',predictions=predictions.tolist(),actuals=observations[3:].tolist(),
            walk_forward_errors=errors.tolist(),mean_error=errors.mean(axis=0).tolist(),rmse=np.sqrt(np.mean(errors**2,axis=0)).tolist(),
            bootstrap_centering='Subtract full historical mean error; report bias separately, no automatic base forecast correction',
            note="Each one-year reference prediction uses only the preceding three annual driver observations. Bootstrap innovations are centered over the full available history, not used as a point-in-time backtest. Current-vintage statements can contain revisions: not externally validated forecast probabilities. Two-year blocks, fading shocks and terminal extrapolation remain assumptions.")
        data['dcf_calibration_status'].update(status='ROLLING_ERRORS_CURRENT_VINTAGE',available_errors=len(residuals))
    return replace(model,n_years=years,growth=path,ebit_margin=margin_path,
                   da_forecast=da_path,capex_forecast=capex_path,
                   nwc_forecast=nwc_path)
