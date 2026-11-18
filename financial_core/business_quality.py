"""62 evidence requirements plus period-coherent financial diagnostics.

Unknown evidence never becomes PASS. Screening thresholds are disclosed analyst
policies, not empirically calibrated probabilities or certification of a moat.
"""
import math
from hashlib import sha256
from pathlib import Path
from datetime import datetime
import numpy as np

QUALITY=[
'Poder de fijación de precios','ROIC superior a WACC a través del ciclo','Intensidad de capital y mantenimiento','Costes de cambio','Efecto red o escala local','Recurrencia de ingresos','Concentración de clientes y proveedores','Disrupción tecnológica y regulatoria','Conversión acumulada de beneficios a FCF en cinco FY','Control de cobros e inventarios','Capex frente a amortización y crecimiento','Repetición de ajustes non-GAAP','SBC y dilución por acción','Reconocimiento de ingresos','Pasivos y compromisos fuera de balance','Deuda neta / EBITDA','Cobertura de intereses','Vencimientos de deuda','Deuda fija y variable','Liquidez y supervivencia de cuatro trimestres','Compras personales de directivos','Asignación de capital','Incentivos ligados a ROIC y FCF por acción','Sostenibilidad del dividendo','Gobernanza y minoritarios','FCF yield de ciclo normalizado','Suma de partes','EV/EBIT histórico y comparables','Margen de seguridad del 30%-50%','Causa reversible de infravaloración','Catalizador verificable a 1-3 años','Asimetría de escenarios y pérdida permanente']
ADVANCED=['Monte Carlo del valor intrínseco','ROIIC a tres y cinco años','Capitalización económica de intangibles','Beneish, Altman y Ohlson con ámbito válido','DuPont de cinco factores y persistencia de márgenes','Sloan por cambios de balance','Demanda, elasticidad y apalancamiento operativo','Fama-French 5 + momentum con inferencia HAC','Reverse DCF y base rates','Cohortes, LTV/CAC y retención','CCC y estacionalidad','WACC por divisiones e iliquidez','Reinversión y múltiplos EV/NOPAT','Stress de covenants','Retardos de commodities y FX']
SUBJECTIVE=['Franqueza en cartas a accionistas','Cultura y descentralización','Mentalidad de propietario','Barreras a la réplica competitiva','Earnings calls y cambios de narrativa','Scuttlebutt con referencias contrastadas','Fricción de cambiar proveedor','Obsolescencia silenciosa','Disciplina de adquisiciones','Independencia efectiva del consejo','Actuación en crisis anteriores','Claridad del modelo de negocio','Licencia social y dependencia regulatoria','Sucesión y personas clave','Narrativa de mercado y tesis alternativa']
CRITICAL={'Q01','Q02','Q09','Q14','Q15','Q16','Q17','Q18','Q25','Q29','Q30','Q31','Q32'}

def numeric(x):return isinstance(x,(int,float,np.floating)) and not isinstance(x,(bool,np.bool_)) and math.isfinite(x)
def divide(a,b):return float(a/b) if numeric(a) and numeric(b) and b>0 else None
def fields(row):return {k:v.get('value') if isinstance(v,dict) else v for k,v in row.get('values',{}).items()}

def capitalize_research(expenses,life,ebit,invested_capital):
    """Full-expense capitalization at year-end; amortize prior vintages straight-line."""
    if not isinstance(life,int) or isinstance(life,bool) or not 1<=life<=15 or len(expenses)<life+1 or any(not numeric(v) or v<0 for v in expenses):raise ValueError('Full nonnegative R&D vintages for useful life + 1 years required')
    if not all(numeric(v) for v in (ebit,invested_capital)):raise ValueError('Finite EBIT and IC required')
    asset=sum(expenses[-1-age]*(1-age/life) for age in range(life))
    amort=sum(expenses[-life-1:-1])/life
    return dict(research_asset=asset,amortization=amort,adjusted_ebit=ebit+expenses[-1]-amort,adjusted_invested_capital=invested_capital+asset,life=life,definition='Assumed life, full current expense capitalized at closing; prior vintages amortized. No tax/deferred-tax reconstruction and no automatic DCF override.')

def build_business_quality(result):
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    raw=sorted(data.get('statements',[]),key=lambda r:r.get('period',''))
    rows=[];errors=[]
    if len({r.get('period') for r in raw})!=len(raw):
        errors.append('Cierres fiscales duplicados: se bloquean las ventanas, no se elige una revisión arbitraria');raw=[]
    for row in raw:
        try:
            day=datetime.fromisoformat(row['period']).date()
            if row.get('currency') and day<=datetime.now().date():rows.append(row)
        except (KeyError,TypeError,ValueError):errors.append('FY inválido')
    # Only the most recent consecutive, same-currency cohort can form a window.
    coherent=[]
    for row in rows:
        if coherent:
            days=(datetime.fromisoformat(row['period'])-datetime.fromisoformat(coherent[-1]['period'])).days
            if not 330<=days<=380 or row['currency']!=coherent[-1]['currency']:
                errors.append('Ventana reiniciada por salto FY, duplicado o cambio de divisa');coherent=[]
        coherent.append(row)
    vals=[fields(r) for r in coherent];current=vals[-1] if vals else {};previous=vals[-2] if len(vals)>1 else {}
    f=data.get('fundamentals',{});bank=f.get('report_type') in {'banking','insurance'} or 'financial' in str(f.get('sector','')).lower()
    criteria={}
    for prefix,labels in [('Q',QUALITY),('A',ADVANCED),('S',SUBJECTIVE)]:
        for i,label in enumerate(labels,1):
            key=f'{prefix}{i:02}';criteria[key]=dict(id=key,label=label,status='UNKNOWN',value=None,definition='Requiere evidencia específica, fechada y atribuible; no se deduce de ratios agregados.',periods=[],sources=[])
    sources=list(dict.fromkeys(v.get('source') for row in coherent for v in row.get('values',{}).values() if isinstance(v,dict) and isinstance(v.get('source'),str)))
    def setrow(key,status,value,definition,periods=None):
        criteria[key].update(status=status,value=value,definition=definition,periods=periods or [r['period'] for r in coherent],sources=sources)
    def threshold(key,value,passes,definition,periods=None):
        if numeric(value):setrow(key,'PASS' if passes(value) else 'FAIL',float(value),definition,periods)
    metrics={};history=[]
    for i,(row,v) in enumerate(zip(coherent,vals)):
        tax=divide(v.get('income_tax'),v.get('pretax_income'))
        if tax is not None and not 0<=tax<=1:tax=None
        nopat=v['ebit']*(1-tax) if numeric(v.get('ebit')) and tax is not None else None
        equity=v.get('total_equity',v.get('equity'))
        if not numeric(equity) and numeric(v.get('common_equity')) and numeric(v.get('minorities')):equity=v['common_equity']+v['minorities']
        ic=v['debt']+equity-v['cash'] if all(numeric(x) for x in (v.get('debt'),equity,v.get('cash'))) else None
        prior=history[-1]['invested_capital'] if history else None
        roic=divide(nopat,(ic+prior)/2) if numeric(ic) and numeric(prior) and ic>0 and prior>0 else None
        fcf=v['operating_cashflow']-v['capex'] if all(numeric(v.get(k)) for k in ('operating_cashflow','capex')) else None
        sbc=v.get('sbc');cash_after_sbc=fcf-sbc if numeric(fcf) and numeric(sbc) else None
        history.append(dict(period=row['period'],currency=row['currency'],revenue=v.get('revenue'),nopat=nopat,invested_capital=ic,roic=roic,fcf_proxy=fcf,sbc=sbc,cash_after_sbc_proxy=cash_after_sbc))
    wacc=result.get('layers',{}).get('3',{}).get('metrics',{}).get('wacc')
    if len(history)>=5 and all(numeric(v['roic']) for v in history[-5:]) and numeric(wacc) and not bank:
        spread=min(v['roic']-wacc for v in history[-5:])
        setrow('Q02','COMPUTED',spread,'Mínimo ROIC anual (NOPAT/IC medio) menos WACC actual en 5 FY; no es una curva histórica de WACC ni prueba un ciclo completo. No se aprueba la persistencia competitiva solo por este contraste.')
    for horizon in (3,5):
        value=None;reason='Se requieren '+str(horizon+1)+' cierres anuales consecutivos'
        if len(history)>=horizon+1:
            a,b=history[-horizon-1],history[-1]
            if all(numeric(v) for v in (a['nopat'],b['nopat'],a['invested_capital'],b['invested_capital'])):
                delta=b['invested_capital']-a['invested_capital']
                if delta>max(abs(a['invested_capital'])*.01,1e-9):value=(b['nopat']-a['nopat'])/delta;reason='ΔNOPAT/ΔIC entre extremos; no rentabilidad anualizada. Separar adquisiciones/desinversiones y cambios contables.'
                else:reason='ΔIC no positivo o menor que 1% del IC inicial; no se publica un ROIIC explosivo por denominador pequeño.'
        metrics['roiic_'+str(horizon)+'y']=dict(value=value,definition=reason)
    if any(numeric(v['value']) for k,v in metrics.items()):setrow('A02','COMPUTED',{k:v for k,v in metrics.items()},'ROIIC por ventana disponible; no prueba rentabilidad causal del gasto incremental.')
    if len(vals)>=5 and all(numeric(v.get('net_income')) and numeric(h['fcf_proxy']) for v,h in zip(vals[-5:],history[-5:])) and not bank:
        conversion=divide(sum(h['fcf_proxy'] for h in history[-5:]),sum(v['net_income'] for v in vals[-5:]))
        threshold('Q09',conversion,lambda v:v>=1,'Σ(CFO−Capex)/ΣNI en 5 FY consecutivos, NI acumulado positivo. Caja después de Capex; no FCFF ni FCFE completo.',[r['period'] for r in coherent[-5:]])
    ebitda=current['ebit']+current['depreciation'] if all(numeric(current.get(k)) for k in ('ebit','depreciation')) else None
    netdebt=current['debt']-current['cash'] if all(numeric(current.get(k)) for k in ('debt','cash')) else None
    if not bank:
        threshold('Q16',divide(netdebt,ebitda),lambda v:v<2,'(Deuda bruta−efectivo)/[EBIT+D&A del mismo FY], umbral de investigación <2x. Sin ajustar leases ni ciclo por falta de detalle.')
        threshold('Q17',divide(current.get('ebit'),current.get('interest')),lambda v:v>5,'EBIT/gasto financiero reportado del mismo FY >5x; interés cero no se transforma en cobertura infinita.')
    if history and numeric(history[-1]['cash_after_sbc_proxy']):
        setrow('Q13','COMPUTED',{'fcf_after_sbc':history[-1]['cash_after_sbc_proxy'],'sbc_to_revenue':divide(current.get('sbc'),current.get('revenue'))},'CFO−Capex−SBC: diagnóstico de caja económica, no ajuste adicional al DCF. EBIT ya reconoce SBC; restarlo otra vez al FCFF duplicaría el coste.')
    if len(vals)>=3 and not bank:
        growth_checks=[]
        for old,new in zip(vals[-3:-1],vals[-2:]):
            row={}
            for key in ('revenue','receivables','inventory'):
                r=divide(new.get(key),old.get(key));row[key]=r-1 if numeric(r) else None
            growth_checks.append(row)
        metrics['working_capital_growth']=growth_checks
        if all(all(numeric(r[k]) for k in ('revenue','receivables','inventory')) for r in growth_checks):
            setrow('Q10','REVIEW' if all(r['receivables']>r['revenue'] or r['inventory']>r['revenue'] for r in growth_checks) else 'COMPUTED',growth_checks,'Dos intervalos anuales: crecimiento de cobros/inventarios frente a ventas. Mayor crecimiento exige investigar, no demuestra maquillaje contable.')
    metrics['capital_intensity']=dict(capex_to_revenue=divide(current.get('capex'),current.get('revenue')),capex_to_da=divide(current.get('capex'),current.get('depreciation')),definition='Capex total reportado; no se identifica mantenimiento frente a expansión sin desglose.')
    if len(vals)>1 and not bank:
        assets=current.get('assets');parts=[current.get('current_assets'),previous.get('current_assets'),current.get('cash'),previous.get('cash'),current.get('current_liabilities'),previous.get('current_liabilities'),current.get('current_debt'),previous.get('current_debt'),current.get('depreciation')]
        if all(numeric(v) for v in parts) and numeric(assets) and assets>0:
            ca,pa,c,pc,cl,pcl,sd,psd,da=parts;sloan=(ca-pa-(c-pc)-(cl-pcl)+(sd-psd)-da)/assets
            setrow('A06','COMPUTED',sloan,'[(ΔCA−Δcash)−(ΔCL−Δdeuda CP)−D&A]/activos de cierre; modelo de balance, distinto de (NI−CFO)/activos. No demuestra fraude.')
        common=all(numeric(v) for v in (current.get('common_net_income'),current.get('common_equity'),previous.get('common_equity')))
        eq=current.get('common_equity') if common else current.get('equity');peq=previous.get('common_equity') if common else previous.get('equity')
        earnings=current.get('common_net_income') if common else current.get('net_income')
        if all(numeric(v) for v in (current.get('net_income'),current.get('pretax_income'),current.get('ebit'),current.get('revenue'),current.get('assets'),previous.get('assets'),eq,peq)):
            avgassets=(current['assets']+previous['assets'])/2;avgeq=(eq+peq)/2
            ratios=[divide(earnings,current['pretax_income']),divide(current['pretax_income'],current['ebit']),divide(current['ebit'],current['revenue']),divide(current['revenue'],avgassets),divide(avgassets,avgeq)]
            if all(numeric(v) for v in ratios):metrics['dupont_5']=dict(factors=ratios,roe=float(np.prod(ratios)),direct_roe=divide(earnings,avgeq),reconciliation_error=float(np.prod(ratios))-earnings/avgeq,equity_basis='common' if common else 'consolidated')
        rev=current.get('revenue');cogs=rev-current['gross_profit'] if numeric(rev) and numeric(current.get('gross_profit')) else None
        ccc={}
        for label,key,den in [('dso','receivables',rev),('dio','inventory',cogs),('dpo','trade_payables',cogs)]:
            avg=(current[key]+previous[key])/2 if numeric(current.get(key)) and numeric(previous.get(key)) else None
            r=divide(avg,den);ccc[label]=r*365 if numeric(r) else None
        if all(numeric(v) for v in ccc.values()):ccc['ccc']=ccc['dso']+ccc['dio']-ccc['dpo']
        metrics['cash_cycle']=dict(**ccc,definition='Saldo medio FY / flujo anual ×365. No desestacionalizado; DPO requiere proveedores comerciales, no pasivo corriente total.')
        if numeric(ccc.get('ccc')):setrow('A11','COMPUTED',metrics['cash_cycle'],'CCC anual; el ajuste estacional exige datos trimestrales que no se han inferido.')
    if 'dupont_5' in metrics:setrow('A05','COMPUTED',metrics['dupont_5'],'Identidad de cinco factores usando activos y patrimonio medios. Persistencia AR(1) se publica por separado si existe muestra suficiente.')
    margins=[divide(v.get('ebit'),v.get('revenue')) for v in vals]
    if len(margins)>=8 and all(numeric(v) for v in margins) and np.std(margins[:-1])>1e-8:
        design=np.column_stack([np.ones(len(margins)-1),margins[:-1]]);a,b=np.linalg.lstsq(design,margins[1:],rcond=None)[0]
        metrics['margin_ar1']=dict(intercept=float(a),coefficient=float(b),observations=len(margins)-1,stationary=bool(abs(b)<1),half_life_years=float(math.log(.5)/math.log(b)) if 0<b<1 else None,qualification='Ajuste descriptivo anual; no se asume persistencia futura ni se usa como forecast automático.')
    scenarios=result.get('layers',{}).get('2',{}).get('metrics',{}).get('scenarios',{})
    base=scenarios.get('base',{}).get('target_price');price=result.get('price')
    mos=1-price/base if numeric(base) and base>0 and numeric(price) and price>0 else None
    threshold('Q29',mos,lambda v:v>=.3,'Margen de seguridad =1−precio/valor base. 30% MOS exige valor/precio≥1/0,70; no equivale a upside del 30%. No exige descartar oportunidades por MOS>50%.')
    metrics['valuation_margin_of_safety']=mos
    if result.get('valuation_explanation',{}).get('implied_assumptions'):setrow('A09','COMPUTED',result['valuation_explanation']['implied_assumptions'],'Inversión numérica del DCF canónico; base rates comparables no disponibles si no hay universo histórico.')
    if result.get('layers',{}).get('4',{}).get('metrics'):setrow('A01','COMPUTED',None,'Monte Carlo disponible en L4; distribución de valor condicional a inputs, no VaR de pérdidas negociables ni predicción calibrada.')
    scores=result.get('diagnostics',{}).get('metrics',{})
    if scores:setrow('A04','REVIEW',scores,'Scores existentes con ámbito declarado. No se ha calibrado Ohlson ni una probabilidad de default a 12-24 meses para este emisor.')
    if bank:
        for key in ('Q02','Q03','Q09','Q10','Q11','Q16','Q17','Q20','A02','A06','A11','A13'):
            setrow(key,'NOT_APPLICABLE',None,'Financiera: no se aplica el ratio industrial. Se requieren capital regulatorio, calidad crediticia, reservas y modelos propios; esto no constituye aprobación.')
    # External analyst opinions are useful evidence to read, never machine PASS.
    extra=data.get('business_quant_inputs') or {}
    from financial_core.advanced_business import factor_regression,operating_leverage,covenant_stress
    calculators={'ff6':('A08',factor_regression),'operating_leverage':('A07',operating_leverage),'covenants':('A14',covenant_stress),'intangibles':('A03',capitalize_research)}
    for name,(criterion,calculate) in calculators.items():
        if name not in extra:continue
        try:
            metrics[name]=calculate(**extra[name]);setrow(criterion,'COMPUTED',metrics[name],'Inputs explícitos del analista. '+metrics[name].get('definition','No ajuste automático al DCF canónico.'))
            citation=(data.get('business_quant_sources') or {}).get(name,{})
            if not isinstance(citation,dict):citation={}
            criteria[criterion]['sources']=[citation['source']] if citation.get('source') else []
            criteria[criterion]['input_origin']='ANALYST_INPUTS'
        except (TypeError,ValueError,ArithmeticError) as exc:setrow(criterion,'REVIEW',None,'Inputs rechazados: '+str(exc))
    for key,review in (data.get('quality_evidence') or {}).items():
        if key not in criteria or not isinstance(review,dict):continue
        if review.get('source') and review.get('date') and review.get('claim'):
            criteria[key]['analyst_evidence']=review
            criteria[key]['sources']=list(dict.fromkeys(criteria[key]['sources']+[review['source']]))
            if criteria[key]['status']=='UNKNOWN':criteria[key].update(status='REVIEW',definition='Opinión aportada con fuente y fecha; pendiente de contrastar contenido, contraevidencia y vigencia.')
    items=list(criteria.values());applicable=[r for r in items if r['status']!='NOT_APPLICABLE']
    known=[r for r in applicable if r['status'] in {'PASS','FAIL','COMPUTED'}];fails=[r['id'] for r in applicable if r['status']=='FAIL'];critical=[k for k in CRITICAL if criteria[k]['status'] not in {'PASS','NOT_APPLICABLE'}]
    formula_hash=sha256(Path(__file__).read_bytes()+Path(__file__).with_name('advanced_business.py').read_bytes()).hexdigest()
    from financial_core.company_facts import MIN_PASSED_CRITERIA
    documented=sum(r['status']=='PASS' and bool(r.get('sources')) and bool(r.get('periods')) for r in items)
    return dict(version='business-quality-v2',formula_sha256=formula_hash,input_observed_at=result.get('observed_at'),criteria=items,metrics=metrics,annual_history=history,period_errors=errors,
        summary=dict(total=62,applicable=len(applicable),known=len(known),coverage=len(known)/len(applicable) if applicable else 0,passes=sum(r['status']=='PASS' for r in items),documented_passes=documented,minimum_passes_required=MIN_PASSED_CRITERIA,pass_shortfall=max(0,MIN_PASSED_CRITERIA-documented),failures=fails,critical_pending=sorted(critical)),
        decision='RESEARCH_ONLY' if documented<MIN_PASSED_CRITERIA or any(r['status']=='FAIL' and r['id'] in CRITICAL-{'Q29'} for r in items) or documented/max(1,sum(r['status'] in {'PASS','FAIL'} for r in items))<.70 else 'REVIEW_CANDIDATE',automated_purchase_allowed=False,
        definitions=['No es una probabilidad de calidad o rentabilidad. UNKNOWN no equivale a FAIL ni a PASS.','Los 32 filtros y 30 pilares se muestran sin inventar entrevistas, tono de voz o datos de cuota.','No se mezclan moneda, FY, múltiplos de mercado y datos contables como si fueran coetáneos.','Los criterios COMPUTED son diagnósticos parciales, no aprobación del requisito completo.'])
