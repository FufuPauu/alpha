"""Dated accounting facts and cash-conversion diagnosis, with operand lineage.

The deterioration thresholds are disclosed research rules, not fraud/default
probabilities. Missing cash-flow detail never proves a working-capital cause.
"""
from datetime import date,datetime
import math
import statistics

MIN_PASSED_CRITERIA = 3


def research_tier(result,*,blocked=False):
    """Separate research candidacy from a corroborated thesis and from execution."""
    from financial_core.sector_policy import sector_policy
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    quality=result.get('business_quality') or {};sector=sector_policy(result)
    pending=['Criterio '+k for k in quality.get('summary',{}).get('critical_pending',[])]
    pending.extend(sector.get('missing',[]))
    review=data.get('thesis_review') or {}
    checks=review.get('source_checks') or []
    try:
        reviewed=datetime.fromisoformat(review['reviewed_at']).date()
        dated=reviewed<=date.today()
    except (ValueError,TypeError,KeyError):dated=False
    corroborated=review.get('status')=='CORROBORATED' and bool(review.get('reviewer')) and dated and isinstance(checks,list) and len(checks)>=2 and all(isinstance(c,dict) and c.get('status')=='CORROBORATED' and c.get('source') for c in checks)
    corroborated=corroborated and {'company','sector','qualitative'}.issubset(set(review.get('scope') or []))
    if corroborated:
        accepted=review.get('accepted_limits') or {}
        pending=[item for item in pending if not isinstance(accepted.get(item),str) or len(accepted[item].strip())<20]
    if not corroborated:pending.append('Contraste documental de la tesis por un revisor identificado')
    status='BLOCKED' if blocked else 'VALIDATED' if not pending else 'PROVISIONAL'
    return dict(status=status,pending=pending,reviewer=review.get('reviewer'),accepted_limits=review.get('accepted_limits',{}) if corroborated else {},definition='Validada documentalmente por el revisor identificado dentro del alcance y límites declarados; no predicción certificada ni autorización automática de compra.',automated_purchase_allowed=False)


def apply_investment_gate(result):
    quality=result.get('business_quality') or {}
    unique={r['id']:r for r in quality.get('criteria',[])}
    passes=sum(r.get('status')=='PASS' and bool(r.get('sources')) and bool(r.get('periods')) for r in unique.values())
    facts=result.get('financial_facts') or build_company_facts(result)
    reasons=[]
    if passes<MIN_PASSED_CRITERIA:reasons.append('INSUFFICIENT_SOLID_EVIDENCE')
    if facts.get('cash_conversion',{}).get('status')=='SEVERE':reasons.append('SEVERE_CASH_CONVERSION_DETERIORATION')
    if facts.get('balance_check',{}).get('status')=='FAIL':reasons.append('ACCOUNTING_BALANCE_MISMATCH')
    forecast=(result.get('data') or result.get('snapshot',{}).get('data',{})).get('forecast_reconciliation') or {}
    if 'residual_income' not in result.get('layers',{}).get('2',{}).get('metrics',{}) and forecast.get('status')!='PASS':reasons.append('YEAR1_FORECAST_REVIEW')
    if quality.get('decision')!='REVIEW_CANDIDATE':reasons.append('CRITICAL_EVIDENCE_PENDING')
    if any(r.get('status')=='FAIL' for r in result.get('checkpoints',[])+result.get('nodes',[])):reasons.append('NUMERICAL_CHECK_FAILED')
    mc=result.get('layers',{}).get('4',{}).get('metrics',{})
    if mc and not (mc.get('numerical_checkpoints') or [{}])[-1].get('converged'):reasons.append('MONTE_CARLO_NOT_CONVERGED')
    tier=research_tier(result,blocked=bool(reasons));result['research_validation']=tier
    result['investment_gate']=dict(status=tier['status'],required=MIN_PASSED_CRITERIA,
        documented_passes=passes,reasons=reasons,definition='Se exige evidencia suficiente y coherente; no un recuento fijo de 29. UNKNOWN no es aprobado.')
    if tier['status']!='VALIDATED' and result.get('final'):
        final=result['final'];final.setdefault('model_rating',final.get('rating'))
        final.update(rating='UNRATED',actionable=False,decision_status='BLOCKED_BY_EVIDENCE')
    elif result.get('final'):
        final=result['final'];final['rating']=final.get('model_rating',final.get('rating','UNRATED'))
        final.update(actionable=False,decision_status='DOCUMENTED_REVIEW')
    return result


def finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v)


def build_company_facts(result):
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    raw=data.get('statements') or []
    errors=[]; rows=[]; seen=set()
    for r in sorted(raw,key=lambda r:str(r.get('period',''))):
        try:
            day=date.fromisoformat(r['period'])
            if day>date.today() or not r.get('currency'):raise ValueError('Future/undated currency')
            if r['period'] in seen:raise ValueError('Duplicate fiscal close')
            seen.add(r['period']);rows.append(r)
        except (ValueError,KeyError,TypeError):errors.append('FY inválido o duplicado: '+str(r.get('period')))
    if errors:rows=[]  # No arbitrary choice between duplicate/revised closes.
    cohort=[]
    for r in rows:
        if cohort and (r['currency']!=cohort[-1]['currency'] or not 330<=(date.fromisoformat(r['period'])-date.fromisoformat(cohort[-1]['period'])).days<=380):cohort=[]
        cohort.append(r)
    current=cohort[-1] if cohort else {};prior=cohort[-2] if len(cohort)>1 else {}
    def operand(row,key):
        cell=row.get('values',{}).get(key)
        if not isinstance(cell,dict) or not finite(cell.get('value')):return None
        if cell.get('currency') and cell['currency']!=row.get('currency'):return None
        if cell.get('period') and cell['period']!=row.get('period'):return None
        expected='shares' if key.endswith('_shares') else 'currency'
        if cell.get('unit') not in {None,expected}:return None
        return dict(field=key,value=cell['value'],source=cell.get('source') or row.get('source'),
                    period=row.get('period'),currency=row.get('currency'),unit=expected)
    def value(row,key):
        c=operand(row,key);return c['value'] if c else None
    f=data.get('fundamentals') or {}
    financial=f.get('report_type') in {'banking','insurance'} or any(x in str(f.get('sector','')).lower() for x in ('financial','finance','bank','insurance'))
    metrics={}
    def metric(key,label,formula,fields,calculate,*,industrial=False,unit='ratio'):
        inputs=[operand(current,k) for k in fields]
        status='NOT_APPLICABLE' if industrial and financial else 'MISSING'
        answer=None
        if status!='NOT_APPLICABLE' and all(inputs):
            try:
                answer=calculate(*[v['value'] for v in inputs])
                if not finite(answer):answer=None
                status='CALCULATED' if answer is not None else 'INVALID_DENOMINATOR'
            except (ZeroDivisionError,ValueError,OverflowError):status='INVALID_DENOMINATOR'
        metrics[key]=dict(label=label,value=answer,status=status,formula=formula,unit=unit,
            period=current.get('period'),currency=current.get('currency'),inputs=[v for v in inputs if v],
            missing_fields=[k for k,c in zip(fields,inputs) if c is None])
    div=lambda a,b:a/b if b>0 else None
    metric('current_ratio','Liquidez corriente','Activo corriente / pasivo corriente',['current_assets','current_liabilities'],div,industrial=True)
    metric('quick_ratio','Liquidez inmediata estricta','(Efectivo + inversiones CP + clientes) / pasivo corriente',['cash','short_term_investments','receivables','current_liabilities'],lambda c,s,r,l:(c+s+r)/l if l>0 else None,industrial=True)
    metric('cash_ratio','Cobertura con caja e inversiones CP','(Efectivo + inversiones CP) / pasivo corriente',['cash','short_term_investments','current_liabilities'],lambda c,s,l:(c+s)/l if l>0 else None,industrial=True)
    metric('cash_only_ratio','Cobertura solo con efectivo','Efectivo / pasivo corriente; excluye inversiones CP',['cash','current_liabilities'],div,industrial=True)
    metric('debt_to_assets','Deuda / activos','Deuda financiera bruta / activos',['debt','assets'],div,industrial=True)
    metric('debt_to_equity','Deuda / patrimonio','Deuda financiera bruta / patrimonio consolidado positivo',['debt','equity'],div,industrial=True)
    metric('cfo_to_current_liabilities','CFO / pasivo corriente','CFO FY / pasivo corriente de cierre',['operating_cashflow','current_liabilities'],div,industrial=True)
    metric('operating_margin','Margen EBIT','EBIT / ingresos FY',['ebit','revenue'],div)
    metric('net_margin','Margen neto','Beneficio neto consolidado / ingresos FY',['net_income','revenue'],div)
    metric('gross_margin','Margen bruto','Beneficio bruto / ingresos FY',['gross_profit','revenue'],div)
    metric('cfo_margin','Margen de caja operativa','CFO / ingresos FY',['operating_cashflow','revenue'],div,industrial=True)
    metric('fcf_margin','Margen de caja tras Capex','(CFO − Capex) / ingresos FY; no FCFF',['operating_cashflow','capex','revenue'],lambda c,k,r:(c-k)/r if r>0 and k>=0 else None,industrial=True)
    metric('capex_to_sales','Capex / ingresos','Capex bruto / ingresos FY',['capex','revenue'],lambda c,r:c/r if r>0 and c>=0 else None,industrial=True)
    metric('cash_conversion','Conversión CFO/beneficio','CFO / beneficio neto positivo FY',['operating_cashflow','net_income'],div,industrial=True)
    for key,denominator,label in [('price_earnings','common_net_income','Capitalización / beneficio común FY'),('price_book','common_equity','Capitalización / patrimonio común FY')]:
        income=operand(current,denominator);cap=f.get('market_cap')
        coherent_currency=result.get('currency')==current.get('currency')
        value_=cap/income['value'] if income and income['value']>0 and finite(cap) and cap>0 and coherent_currency else None
        metrics[key]=dict(label=label,value=value_,status='CALCULATED' if value_ is not None else 'MISSING',
            formula=label+'; base actual de acciones y balance/resultado FY fechado, no consenso',period=current.get('period'),unit='ratio',
            inputs=([income] if income else [])+[dict(field='market_cap',value=cap,currency=result.get('currency'),source='Precio y acciones del snapshot')],
            missing_fields=[] if value_ is not None else ['Capitalización y dato común positivos en la misma moneda'])
    assets=value(current,'assets');liab=value(current,'liabilities');equity=value(current,'total_equity')
    if equity is None:
        equity=value(current,'equity')
        cell=current.get('values',{}).get('equity',{})
        if (cell.get('raw_code') or cell.get('tag')) in {'Stockholders Equity','StockholdersEquity'} and value(current,'minorities') is not None:
            equity=equity+value(current,'minorities') if equity is not None else None
    balance=dict(status='MISSING',difference=None,relative_error=None,definition='Activos − pasivos − patrimonio consolidado del mismo FY; tolerancia 0,1% por redondeo')
    if all(finite(v) for v in (assets,liab,equity)) and assets>0:
        difference=assets-liab-equity;relative=abs(difference)/max(assets,abs(liab)+abs(equity),1)
        balance.update(status='PASS' if relative<=.001 else 'FAIL',difference=difference,relative_error=relative)
    history=[]
    for r in cohort[-6:]:
        ni=value(r,'net_income');cfo=value(r,'operating_cashflow');capex=value(r,'capex');rev=value(r,'revenue')
        history.append(dict(period=r['period'],currency=r['currency'],net_income=ni,cfo=cfo,capex=capex,revenue=rev,
            conversion=cfo/ni if finite(cfo) and finite(ni) and ni>0 else None,
            fcf=cfo-capex if finite(cfo) and finite(capex) and capex>=0 else None,
            cfo_margin=cfo/rev if finite(cfo) and finite(rev) and rev>0 else None))
    cash=cash_conversion_diagnosis(history,financial=financial)
    history_prices=data.get('price_history') or [];volume=[];dates=set();market_status='MISSING'
    for p in sorted(history_prices,key=lambda p:str(p.get('date','')))[-20:]:
        try:
            day=date.fromisoformat(str(p['date'])[:10]);v=p.get('volume')
            if day>date.today() or day in dates or not finite(v) or v<0:raise ValueError()
            dates.add(day);volume.append(v)
        except (ValueError,KeyError,TypeError):volume=[];break
    if len(volume)==20:
        market_status='CALCULATED' if 0<=(date.today()-max(dates)).days<=7 else 'STALE'
    avg=statistics.mean(volume) if len(volume)==20 and market_status=='CALCULATED' else None
    metrics['average_daily_volume_20d']=dict(label='Volumen medio de 20 sesiones',value=avg,status=market_status,
        formula='Media de unidades negociadas reportadas en 20 sesiones completas; no profundidad del libro',unit='shares_per_day',
        period=max(dates).isoformat() if dates else None,source=data.get('history_metadata',{}).get('source'),
        inputs=[],missing_fields=[] if avg is not None else ['20 sesiones recientes con volumen válido'])
    # Adjusted close * raw volume is not an observed cash turnover.
    metrics['daily_turnover']=dict(value=None,status='MISSING',label='Efectivo negociado',unit='currency_per_day',
        formula='Requiere precio sin ajustar y volumen con base de splits conciliada',inputs=[],missing_fields=['Precio/volumen ejecutado coherentes'])
    return dict(version='company-facts-v1',period=current.get('period'),currency=current.get('currency'),
        report_age_days=(date.today()-date.fromisoformat(current['period'])).days if current else None,
        metrics=metrics,balance_check=balance,cash_conversion=cash,cohort_errors=errors,
        limitations=['Liquidez de balance no equivale a liquidez bursátil.','Volumen diario no acredita spread, profundidad ni capacidad de ejecutar una orden.',
                      'Los datos del proveedor pueden estar revisados; no son vintages point-in-time certificados.'])


def cash_conversion_diagnosis(history,*,financial=False):
    base=dict(status='NOT_APPLICABLE' if financial else 'INSUFFICIENT_DATA',history=history,signals=[],
        baseline_conversion=None,latest_conversion=None,conversion_change=None,baseline_cfo_margin=None,cfo_margin_change=None,
        working_capital_cause='NOT_ESTABLISHED',
        policy=dict(conversion_floor=.60,conversion_drop=.30,cfo_margin_drop=.05,baseline_years=3),
        definition='Alerta por reglas sobre FY comparables. Deterioro grave requiere caída de conversión y caída de margen CFO, o CFO negativo con beneficio positivo. No demuestra fraude ni atribuye la causa al circulante.')
    if financial or not history:return base
    cur=history[-1];baseline=history[-4:-1]
    if len(baseline)<3 or not all(finite(r.get('net_income')) and r['net_income']>0 and finite(r.get('cfo')) and finite(r.get('revenue')) and r['revenue']>0 for r in baseline):return base
    if not all(finite(cur.get(k)) for k in ('cfo','net_income','revenue')) or cur['net_income']<=0 or cur['revenue']<=0:
        base['status']='NOT_MEANINGFUL_WITH_LOSS_OR_MISSING';return base
    prior=sum(r['cfo'] for r in baseline)/sum(r['net_income'] for r in baseline)
    prior_margin=sum(r['cfo'] for r in baseline)/sum(r['revenue'] for r in baseline)
    latest=cur['cfo']/cur['net_income'];change=latest-prior;margin_change=cur['cfo']/cur['revenue']-prior_margin
    weak=latest<.6 and change<=-.30;cash_loss=cur['cfo']<0
    signals=[]
    if weak:signals.append('CONVERSION_BELOW_60_AND_DROP_30PP')
    if margin_change<=-.05:signals.append('CFO_MARGIN_DROP_5PP')
    if cash_loss:signals.append('NEGATIVE_CFO_WITH_POSITIVE_EARNINGS')
    status='SEVERE' if cash_loss or weak and margin_change<=-.05 else 'REVIEW' if weak or margin_change<=-.05 else 'NO_RULE_ALERT'
    return dict(base,status=status,signals=signals,baseline_conversion=prior,latest_conversion=latest,
                conversion_change=change,baseline_cfo_margin=prior_margin,cfo_margin_change=margin_change)
