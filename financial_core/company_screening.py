"""Auditable discovery ranking. Scores are policies, never win probabilities.

Prescreening uses only the observed screener cohort. Final screening consumes
canonical layers and their all-draw statistics, never a second valuation model.
"""
from collections import Counter,defaultdict
from bisect import bisect_left,bisect_right
import math
import re
from pydantic import BaseModel, ConfigDict, Field, model_validator
from financial_core.company_facts import build_company_facts, MIN_PASSED_CRITERIA,research_tier


REGION_TARGETS = {'EUROPE': .6, 'USA': .3, 'EMERGING': .1}
STYLE_TARGETS = {'VALUE': .6, 'LARGE': .2, 'SMALL_MID': .2}
SCREEN_VERSION = 'discovery-v6-listing-universe-and-deferred-facts'


class ScreeningFilters(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    min_cap_eur: float = Field(default=50e6, ge=0)
    max_cap_eur: float | None = Field(default=None, gt=0)
    min_observed_coverage: float = Field(default=.45, ge=0, le=1)
    min_roe: float | None = Field(default=None, ge=-2, le=5)
    min_revenue_growth: float | None = Field(default=None, ge=-1, le=10)
    value_min_margin_of_safety: float = Field(default=.30, ge=0, lt=1)
    min_margin_of_safety: float | None = Field(default=None, ge=-5, lt=1)
    max_model_fragility: float = Field(default=.65, ge=0, le=1)
    max_mc_rejection: float = Field(default=.05, ge=0, le=.2)
    min_business_coverage: float = Field(default=.15, ge=0, le=1)
    max_annual_volatility: float | None = Field(default=None, gt=0, le=5)
    min_roic_spread: float | None = Field(default=None, ge=-2, le=5)
    min_roiic_3y: float | None = Field(default=None, ge=-10, le=10)
    min_roiic_5y: float | None = Field(default=None, ge=-10, le=10)
    min_fcf_conversion: float | None = Field(default=None, ge=-10, le=20)
    max_net_debt_to_ebitda: float | None = Field(default=None, ge=-20, le=20)
    min_interest_coverage: float | None = Field(default=None, ge=0, le=100)
    max_terminal_ev_share: float | None = Field(default=None, ge=0, le=5)
    sectors: list[str] = Field(default_factory=list, max_length=30)
    countries: list[str] = Field(default_factory=list, max_length=80)
    min_passed_criteria: int = Field(default=MIN_PASSED_CRITERIA, ge=MIN_PASSED_CRITERIA, le=62)
    min_current_ratio: float | None = Field(default=None,ge=0,le=20)
    min_quick_ratio: float | None = Field(default=None,ge=0,le=20)
    min_cash_only_ratio: float | None = Field(default=None,ge=0,le=20)
    min_cfo_to_current_liabilities: float | None = Field(default=None,ge=-10,le=20)
    max_debt_to_assets: float | None = Field(default=None,ge=0,le=5)
    max_debt_to_equity: float | None = Field(default=None,ge=0,le=100)
    min_cfo_margin: float | None = Field(default=None,ge=-2,le=2)
    min_fcf_margin: float | None = Field(default=None,ge=-2,le=2)
    min_operating_margin: float | None = Field(default=None,ge=-2,le=2)
    min_net_margin: float | None = Field(default=None,ge=-2,le=2)
    max_capex_to_sales: float | None = Field(default=None,ge=0,le=5)
    max_price_earnings: float | None = Field(default=None,gt=0,le=1000)
    max_price_book: float | None = Field(default=None,gt=0,le=100)
    min_average_daily_volume_20d: float | None = Field(default=None,ge=0)

    @model_validator(mode='after')
    def consistent_cap(self):
        if self.max_cap_eur is not None and self.max_cap_eur <= self.min_cap_eur:
            raise ValueError('Capitalización máxima inferior a la mínima')
        if any(not re.fullmatch('[A-Z]{2}',c) for c in self.countries):
            raise ValueError('Países como códigos ISO de dos letras mayúsculas')
        return self


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def quotas(count, targets):
    raw = {k: count*v for k, v in targets.items()}
    result = {k: int(v) for k, v in raw.items()}
    for key in sorted(raw, key=lambda k: -(raw[k]-result[k]))[:count-sum(result.values())]:
        result[key] += 1
    return result


def financial(row):
    text = str(row.get('sector') or '').casefold()
    return any(word in text for word in ('financial', 'finance', 'financier', 'bank', 'insurance'))


def _features(row):
    f = row.get('provider_ratios') or {}
    weights = ({'roe': .30, 'netMargin': .15, 'revenueGrowth': .10,
                'earnings_yield': .25, 'book_yield': .20} if financial(row) else
               {'roe': .20, 'operatingMargin': .20, 'netMargin': .10,
                'revenueGrowth': .15, 'earnings_yield': .20, 'ev_yield': .15})
    values = {k: f.get(k) if number(f.get(k)) else None for k in weights}
    for feature, key in [('earnings_yield', 'pe'), ('book_yield', 'pb'), ('ev_yield', 'evEbitda')]:
        if feature in weights:
            v = f.get(key)
            # A negative multiple is not a cheap positive earnings stream.
            values[feature] = 1/v if number(v) and v > 0 else 0. if number(v) and v < 0 else None
    return weights, values


def prescreen(items, filters=None):
    """Tied midrank percentiles, sector peers where available; missing = no credit.

    Small sectors fall back to the same financial/nonfinancial family, explicitly
    labelled. This is cross-sectional research ranking, not a PIT backtest.
    """
    policy = ScreeningFilters.model_validate(filters or {})
    rows = [dict(r) for r in items]
    features = [_features(r) for r in rows]
    sectors=defaultdict(list);families=defaultdict(list);samples={}
    for j,row in enumerate(rows):
        if row.get('sector'):sectors[row['sector']].append(j)
        families[financial(row)].append(j)
    for i, row in enumerate(rows):
        weights, values = features[i]
        peers = sectors.get(row.get('sector'),[])
        scope = 'SECTOR'
        group=('sector',row.get('sector'))
        if len(peers) < 5:
            peers = families[financial(row)];group=('family',financial(row))
            scope = 'FINANCIAL_FAMILY' if financial(row) else 'NONFINANCIAL_FAMILY'
        components = {}
        for key, weight in weights.items():
            value = values[key]
            if (group,key) not in samples:samples[(group,key)]=sorted(features[j][1][key] for j in peers if number(features[j][1].get(key)))
            sample=samples[(group,key)]
            rank = ((bisect_left(sample,value)+bisect_right(sample,value))/(2*len(sample))
                    if value is not None and sample else None)
            components[key] = dict(value=value, weight=weight, percentile=rank, observed_peers=len(sample))
        coverage = sum(weights[k] for k in weights if values[k] is not None)
        score = 100*sum(c['weight']*(c['percentile'] or 0) for c in components.values())
        failures = []
        cap = row.get('market_cap_eur')
        if not number(cap) or cap < policy.min_cap_eur: failures.append('CAP_MIN_OR_MISSING')
        if policy.max_cap_eur is not None and (not number(cap) or cap > policy.max_cap_eur): failures.append('CAP_MAX')
        pending=[]
        if coverage < policy.min_observed_coverage:
            (pending if row.get('defer_missing_prefilter') else failures).append('OBSERVED_COVERAGE')
        for key, threshold in [('roe', policy.min_roe), ('revenueGrowth', policy.min_revenue_growth)]:
            observed = (row.get('provider_ratios') or {}).get(key)
            if threshold is not None and (not number(observed) or observed < threshold):
                (pending if not number(observed) and row.get('defer_missing_prefilter') else failures).append('MIN_'+key.upper())
        if policy.sectors and row.get('sector') not in policy.sectors: failures.append('SECTOR_FILTER')
        if policy.countries and row.get('country') not in policy.countries: failures.append('COUNTRY_FILTER')
        row.update(preliminary_score=round(score, 6), preliminary_components=components,
                   observed_coverage=coverage, peer_scope=scope, peer_count=len(peers),
                   filter_failures=failures,prefilter_pending=pending, prescreen_eligible=not failures)
    rows.sort(key=lambda r: (-r['preliminary_score'], str(r.get('ticker'))))
    return dict(items=rows, eligible_count=sum(r['prescreen_eligible'] for r in rows),
                filters=policy.model_dump(), version=SCREEN_VERSION,
                score_definition='Percentiles con empates por sector (mínimo 5 emisores); alternativa por familia financiera/industrial. Pesos observados sin renormalizar: ausencia no recibe puntos. Capitalización no da puntos. Muestra actual, no universo histórico libre de sesgos.')


def research_queue(items, budget, rf_by_currency=None):
    """Spread costly research over regions, sectors and sizes, then replace failures.

    Rf missing in a currency is a disclosed input gap, not a failed calculation
    consuming the region's analysis budget. Source rows remain in the universe.
    """
    rf_by_currency = rf_by_currency or {}
    pending = []; blocked = []
    for row in items:
        if not row.get('prescreen_eligible', True): continue
        if row.get('currency') not in {'EUR', 'USD'} | set(rf_by_currency):
            blocked.append(dict(ticker=row['ticker'], currency=row.get('currency'), reason='MISSING_CURRENCY_RF'))
        else: pending.append(row)
    limits = quotas(budget, REGION_TARGETS)
    selected = []; sectors = Counter(); small = 0;groups=Counter()
    # Interleaving prevents a long Europe queue from hiding all other markets.
    used = Counter()
    while len(selected) < budget:
        regions = [r for r in REGION_TARGETS if used[r] < limits[r] and any(x['region'] == r for x in pending)]
        if not regions: break
        region = min(regions, key=lambda r: used[r]/max(limits[r], 1))
        group = [x for x in pending if x['region'] == region]
        need_small = small < math.ceil((len(selected)+1)*.2)
        def priority(x):
            # Explicit diversification penalty; not a financial estimate.
            from data.research_identity import group_key,is_secondary
            return (groups[group_key(x)],is_secondary(x),x.get('research_visits',0),-(x['preliminary_score']-12*sectors[(region, x.get('sector'))]
                      + (15 if need_small and x.get('capitalization_group') == 'SMALL_MID' else 0)), x['ticker'])
        row = min(group, key=priority)
        pending.remove(row); selected.append(row); used[region] += 1
        from data.research_identity import group_key
        groups[group_key(row)]+=1
        sectors[(region, row.get('sector'))] += 1
        small += row.get('capitalization_group') == 'SMALL_MID'
    return dict(items=selected, quotas=limits, shortfall={r: max(0, limits[r]-used[r]) for r in limits},
                blocked_currency=blocked, diversification_penalty_points=12, small_mid_priority_points=15,
                definition='Presupuesto máximo de investigaciones, separado del objetivo de finalistas. Orden intercalado por región; penaliza repetición sectorial y prioriza small/mid. No asigna capital ni sustituye una región ausente.')


def evaluate_analysis(candidate, full, filters=None):
    policy = ScreeningFilters.model_validate(filters or {})
    l2 = full.get('layers', {}).get('2', {}).get('metrics', {})
    mc = full.get('layers', {}).get('4', {}).get('metrics', {})
    explanation = full.get('valuation_explanation') or {}
    spot = full.get('price'); base = explanation.get('model_base_price')
    if base is None: base = l2.get('base_price', (l2.get('residual_income') or {}).get('target_price'))
    mos = 1-spot/base if number(spot) and spot > 0 and number(base) and base > 0 else None
    quality = full.get('business_quality') or {}; summary = quality.get('summary') or {}
    criteria={r['id']:r for r in quality.get('criteria',[])}
    quality_metrics=quality.get('metrics') or {}
    business_metrics=dict(roic_spread=criteria.get('Q02',{}).get('value'),
        roiic_3y=(quality_metrics.get('roiic_3y') or {}).get('value'),
        roiic_5y=(quality_metrics.get('roiic_5y') or {}).get('value'),
        fcf_conversion=criteria.get('Q09',{}).get('value'),
        net_debt_to_ebitda=criteria.get('Q16',{}).get('value'),
        interest_coverage=criteria.get('Q17',{}).get('value'),
        terminal_ev_share=next((d.get('value') for d in explanation.get('drivers',[]) if d.get('id')=='terminal_share'),None))
    checkpoints = mc.get('numerical_checkpoints') or []
    numerical = checkpoints[-1] if checkpoints else {}
    p = mc.get('percentiles') or {}; fragility = mc.get('fragility'); rejected = mc.get('rejected_fraction')
    history = full.get('quant') or {}; risk = history.get('metrics') or {}
    vol = risk.get('annualized_volatility')
    facts=full.get('financial_facts') or build_company_facts(full)
    forecast=(full.get('data') or full.get('snapshot',{}).get('data',{})).get('forecast_reconciliation') or {}
    documented=sum(r.get('status')=='PASS' and bool(r.get('sources')) and bool(r.get('periods')) for r in criteria.values())
    failures = []
    if candidate.get('country_basis')=='DOMICILE_UNVERIFIED':failures.append('DOMICILE_UNVERIFIED')
    if policy.countries and candidate.get('country') not in policy.countries:failures.append('COUNTRY_FILTER')
    # Deferred provider facts must be tested against the annual analysis, not silently waived.
    fundamentals=(full.get('data') or full.get('snapshot',{}).get('data',{})).get('fundamentals',{})
    if candidate.get('defer_missing_prefilter'):
        f=fundamentals;rev=f.get('revenue');ni=f.get('common_net_income',f.get('net_income'));cap=f.get('market_cap')
        ratios=dict(roe=f.get('roe'),revenueGrowth=f.get('revenue_growth'))
        if number(rev) and rev>0:
            for name,key in [('operatingMargin','ebit'),('netMargin','net_income')]:
                if number(f.get(key)):ratios[name]=f[key]/rev
        if number(cap) and number(ni) and ni!=0:ratios['pe']=cap/ni
        if all(number(f.get(k)) for k in ('ebit','depreciation','debt','cash','market_cap')):
            ebitda=f['ebit']+f['depreciation'];ev=cap+f['debt']-f['cash']
            if ebitda>0 and ev>0:ratios['evEbitda']=ev/ebitda
        weights,values=_features(dict(candidate,provider_ratios=ratios))
        annual_coverage=sum(weights[k] for k,v in values.items() if v is not None)
        if annual_coverage<policy.min_observed_coverage:failures.append('OBSERVED_COVERAGE')
    for key,threshold in [('roe',policy.min_roe),('revenue_growth',policy.min_revenue_growth)]:
        observed=fundamentals.get(key)
        if threshold is not None and (not number(observed) or observed<threshold):failures.append('MIN_'+key.upper())
    if documented<policy.min_passed_criteria:failures.append('INSUFFICIENT_SOLID_EVIDENCE')
    evaluated=sum(r.get('status') in {'PASS','FAIL'} for r in criteria.values())
    if documented/max(evaluated,1)<.70:failures.append('INSUFFICIENT_EVIDENCE_CONSISTENCY')
    if facts.get('balance_check',{}).get('status')=='FAIL':failures.append('ACCOUNTING_BALANCE_MISMATCH')
    if facts.get('cash_conversion',{}).get('status')=='SEVERE':failures.append('SEVERE_CASH_CONVERSION_DETERIORATION')
    if 'residual_income' not in l2 and forecast.get('status')!='PASS':failures.append('YEAR1_FORECAST_REVIEW')
    if facts.get('report_age_days') is not None and facts['report_age_days']>550:failures.append('STALE_FINANCIAL_REPORT')
    if full.get('status') != 'COMPLETE' or mos is None: failures.append('VALUATION_INCOMPLETE')
    if not mc or not all(number(p.get(k)) for k in ('p10', 'p50', 'p90')): failures.append('VALUATION_MC_UNAVAILABLE')
    elif not (p['p10'] <= p['p50'] <= p['p90']): failures.append('MC_QUANTILE_ORDER')
    if mc:
        if numerical.get('converged') is not True: failures.append('MC_NOT_CONVERGED')
        if not number(rejected) or not 0 <= rejected <= policy.max_mc_rejection: failures.append('MC_REJECTION')
        if not number(fragility) or not 0 <= fragility <= policy.max_model_fragility: failures.append('MODEL_FRAGILITY')
    if policy.min_margin_of_safety is not None and (mos is None or mos < policy.min_margin_of_safety): failures.append('MARGIN_OF_SAFETY')
    if (summary.get('coverage') or 0) < policy.min_business_coverage: failures.append('BUSINESS_COVERAGE')
    if history.get('status') != 'OK': failures.append('HISTORICAL_RISK_UNAVAILABLE')
    if policy.max_annual_volatility is not None and (not number(vol) or vol > policy.max_annual_volatility): failures.append('VOLATILITY_LIMIT')
    for key,limit,maximum in [('roic_spread',policy.min_roic_spread,False),('roiic_3y',policy.min_roiic_3y,False),
        ('roiic_5y',policy.min_roiic_5y,False),('fcf_conversion',policy.min_fcf_conversion,False),
        ('net_debt_to_ebitda',policy.max_net_debt_to_ebitda,True),('interest_coverage',policy.min_interest_coverage,False),
        ('terminal_ev_share',policy.max_terminal_ev_share,True)]:
        value=business_metrics[key]
        if limit is not None and (not number(value) or (value>limit if maximum else value<limit)):
            failures.append(('MAX_' if maximum else 'MIN_')+key.upper())
    for name in ScreeningFilters.model_fields:
        key=name[4:]
        if name.startswith(('min_','max_')) and key in facts.get('metrics',{}):
            limit=getattr(policy,name);fact=facts['metrics'][key]
            if limit is not None and (fact.get('status')!='CALCULATED' or not number(fact.get('value')) or (fact['value']>limit if name.startswith('max_') else fact['value']<limit)):
                failures.append(name.upper())
    failed_checks = [str(r.get('check') or r.get('id') or r.get('code') or r.get('name')) for r in full.get('checkpoints', []) if r.get('status') == 'FAIL']
    failed_nodes = [str(r.get('node') or r.get('node_id') or r.get('id') or r.get('code')) for r in full.get('nodes', []) if r.get('status') == 'FAIL']
    if failed_checks: failures.append('MATH_CHECKPOINT_FAIL')
    if failed_nodes: failures.append('CROSS_LAYER_FAIL')
    critical = {'Q01','Q02','Q09','Q14','Q15','Q16','Q17','Q18','Q25','Q29','Q30','Q31','Q32'}
    critical_fails = [r['id'] for r in quality.get('criteria', []) if r['id'] in critical and r.get('status') == 'FAIL']
    # Q29 is the separate VALUE threshold, not an exclusion of fair-priced quality.
    if any(k != 'Q29' for k in critical_fails): failures.append('KNOWN_CRITICAL_BUSINESS_FAIL')
    clip = lambda x: min(1., max(0., x))
    components = dict(valuation=clip((mos+.3)/.8) if mos is not None else 0.,
                      financial_quality=candidate.get('preliminary_score', 0)/100,
                      model_downside=1-fragility if number(fragility) and 0 <= fragility <= 1 else 0.,
                      historical_risk=1/(1+vol) if number(vol) and vol >= 0 and history.get('status') == 'OK' else 0.,
                      evidence=clip(summary.get('coverage') or 0))
    weights = dict(valuation=.30, financial_quality=.25, model_downside=.20, historical_risk=.15, evidence=.10)
    score = 100*sum(weights[k]*v for k,v in components.items())
    eligible = not failures
    unmeasured=[]
    for key,limit,code in [('roiic_5y',policy.min_roiic_5y,'MIN_ROIIC_5Y'),('roiic_3y',policy.min_roiic_3y,'MIN_ROIIC_3Y'),
        ('fcf_conversion',policy.min_fcf_conversion,'MIN_FCF_CONVERSION'),('roic_spread',policy.min_roic_spread,'MIN_ROIC_SPREAD')]:
        if limit is not None and not number(business_metrics.get(key)):unmeasured.append(code)
    if full.get('status')!='COMPLETE':unmeasured.extend(['VALUATION_INCOMPLETE','VALUATION_MC_UNAVAILABLE'])
    value = eligible and mos is not None and mos >= policy.value_min_margin_of_safety
    tier=research_tier(full,blocked=not eligible)
    style = 'VALUE' if value else candidate.get('capitalization_group')
    return dict(ticker=candidate['ticker'], name=candidate.get('name'), region=candidate['region'],
        sector=candidate.get('sector'), currency=candidate.get('currency'), capitalization_group=candidate.get('capitalization_group'),
        analysis_id=full.get('id'), status=full.get('status'), reason=full.get('reason'),unmeasured_filters=unmeasured,
        quality_summary=summary, decision=quality.get('decision', 'RESEARCH_ONLY'),
        pdf=full.get('downloads', {}).get('pdf'), excel=full.get('downloads', {}).get('excel'),
        rank_score=round(score, 6), score_components=components, score_weights=weights,
        quantitative_eligible=eligible, screening_status='QUANT_FILTERS_PASSED' if eligible else 'REVIEW_REQUIRED',
        research_validation=tier,equity_premium_input=(full.get('data') or full.get('snapshot',{}).get('data',{})).get('equity_premium_input'),
        filter_failures=failures, failed_math_checks=failed_checks, failed_cross_layer_nodes=failed_nodes,
        known_critical_failures=critical_fails, research_style=style, value_candidate=value,
        valuation=dict(spot=spot, base_price=base, margin_of_safety=mos, percentiles=p,
            model_fragility=fragility, lower_tail_mean=mc.get('lower_tail_price_mean'), numerical=numerical,
            rejected_fraction=rejected, computed_draws=mc.get('computed_draws'), distribution=mc.get('sampling_distribution'),
            model_probability_definition='Fracción de valores DCF por debajo del spot, condicionada a los supuestos. No es probabilidad empírica de perder dinero.',
            scenarios={k: v.get('target_price') for k,v in l2.get('scenarios', {}).items()}),
        historical_risk=dict(status=history.get('status'), volatility=vol, max_drawdown=risk.get('max_drawdown'),
            sharpe_hac=risk.get('sharpe_hac'), tail_risk=history.get('tail_risk')),
        business_metrics=business_metrics,
        financial_facts=facts,forecast_reconciliation=forecast,
        company_profile=(full.get('data') or full.get('snapshot',{}).get('data',{})).get('company_profile',{}),
        evidence_gate=dict(required_passes=policy.min_passed_criteria,documented_passes=documented,
            missing_passes=max(0,policy.min_passed_criteria-documented),status='PASS' if documented>=policy.min_passed_criteria else 'BLOCKED'),
        research_assessment=dict(mode='RULE_BASED_WITH_OPERAND_LINEAGE',
            verdict='FILTERS_PASSED_PENDING_REVIEW' if eligible else 'BLOCKED_FOR_SELECTION',
            reasons=failures,qualitative_status='INCOMPLETE' if summary.get('critical_pending') else 'REQUIRES_REVIEW',
            macro_status='EXPOSURE_NOT_ESTABLISHED',
            conclusion=f"{documented}/{policy.min_passed_criteria} criterios superados con fuentes y periodos. "+('Revisión de tesis pendiente.' if eligible else 'No seleccionable. Faltan criterios o controles.'),
            limitation='Motor de reglas trazables; no se atribuye una opinión a un LLM no conectado ni se presenta referencia macro como impacto demostrado.'),
        layer_coverage={k:dict(name=v.get('name'),status=v.get('status'),confidence=v.get('confidence'),warnings=v.get('warnings',[])) for k,v in full.get('layers',{}).items()},
        model_warnings=full.get('layers',{}).get('4',{}).get('warnings',[]),
        validation_layers=dict(company=quality.get('decision'), sector=(full.get('sector_policy') or {}).get('decision_status'),
            micro_region='REQUIRES_LOCAL_EVIDENCE', theme_niche='REQUIRES_SPECIFIC_EVIDENCE'),
        automated_purchase_allowed=False)


def select_shortlist(records, count):
    """Maximum-cardinality, then maximum-score region/style constrained selection.

    Each issuer is one edge in a region/style bipartite network. Its capacity
    matrix is totally unimodular: the LP optimum has integral extreme points.
    Missing cells leave explicit deficits rather than silently changing policy.
    """
    region = quotas(count, REGION_TARGETS); style = quotas(count, STYLE_TARGETS)
    eligible = sorted([r for r in records if r.get('quantitative_eligible') and r.get('research_style') in style],
                      key=lambda r: (-r['rank_score'], r['ticker']))
    selected = []
    if eligible and count:
        from scipy.optimize import linprog
        labels = list(region)+list(style)
        constraints = [[int((r['region'] if label in region else r['research_style']) == label) for r in eligible] for label in labels]
        fit = linprog([-10000-r['rank_score'] for r in eligible], A_ub=constraints,
                      b_ub=list(region.values())+list(style.values()), bounds=(0,1), method='highs')
        if not fit.success: raise ValueError('No se pudo resolver la selección restringida: '+fit.message)
        if any(abs(v-round(v)) > 1e-7 for v in fit.x): raise ValueError('Selección fraccionaria inesperada')
        selected = [r for r,v in zip(eligible, fit.x) if v > .5]
    found_regions = Counter(r['region'] for r in selected); found_styles = Counter(r['research_style'] for r in selected)
    return dict(items=selected,provisional_items=[r for r in selected if r.get('research_validation',{}).get('status')!='VALIDATED'],validated_items=[r for r in selected if r.get('research_validation',{}).get('status')=='VALIDATED'], requested=count, eligible_count=len(eligible),
        region_quotas=region, style_quotas=style,
        region_shortfall={k:v-found_regions[k] for k,v in region.items()},
        style_shortfall={k:v-found_styles[k] for k,v in style.items()},
        definition='Lista de investigación con filtros cuantitativos. Cuotas por número, no pesos de cartera. VALUE solo con margen de seguridad y filtros superados; resto de grandes/small-mid excluyente. Evidencia cualitativa pendiente no autoriza compras.')
