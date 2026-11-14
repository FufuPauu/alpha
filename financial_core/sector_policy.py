"""Sector routing is an evidence policy, never a universal DCF certification."""
def sector_policy(result):
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    f=data.get('fundamentals',{});profile=data.get('company_profile',{})
    name=(str(f.get('sector',''))+' '+str(profile.get('industry',''))).lower()
    families=[('financial',['bank','insurance','financial'],['CET1 / solvencia','Coste del riesgo y morosidad','ROE sostenible y capital distribuible'],'Residual Income / DDM, no EV industrial'),
        ('pharma',['biotech','pharmaceut','drug manufacturer'],['Ensayos por activo y fase','Resultados frente al comparador y seguridad','Patentes, caja y dilución','rNPV con probabilidades explícitas y correlación entre activos'],'DCF del negocio comercial; pipeline requiere rNPV específico'),
        ('mining',['mining','gold','silver','copper','steel','metals'],['Reservas y vida de mina','AISC y curva de commodities','Capex de mantenimiento y restauración'],'NAV por activo y DCF de vida finita; no perpetuidad automática'),
        ('defense',['defense','aerospace'],['Backlog financiado y cancelable','Restricciones de exportación','Dependencia presupuestaria y contratos'],'FCFF con escenarios de contratos y presupuesto'),
        ('technology',['technology','software','semiconductor'],['SBC y dilución','Retención / concentración de clientes','Capex, competencia y obsolescencia'],'FCFF con reinversión y dilución explícitas'),
        ('cyclical',['consumer cyclical','automotive','travel','retail'],['Márgenes de ciclo normalizado','Inventarios y apalancamiento operativo','Sensibilidad a empleo y tipos'],'FCFF normalizado a través del ciclo'),
        ('real_estate',['real estate','reit'],['NAV y tasaciones','FFO/AFFO conciliado','Vencimientos de deuda y ocupación'],'NAV / AFFO / DDM con conciliación; FCFF genérico insuficiente')]
    family,requirements,method='general',['Competidores y unidad económica','Reinversión y poder de precios','Deuda, liquidez y riesgos regionales'],'FCFF / DDM condicionado a cuentas comparables'
    for key,words,needed,model in families:
        if any(word in name for word in words):family,requirements,method=key,needed,model;break
    evidence=data.get('sector_evidence',{})
    checks=[dict(requirement=r,status='DOCUMENTED' if isinstance(evidence.get(r),dict) and evidence[r].get('source') and evidence[r].get('date') else 'MISSING',evidence=evidence.get(r)) for r in requirements]
    missing=[c['requirement'] for c in checks if c['status']=='MISSING']
    return dict(family=family,method=method,checks=checks,missing=missing,
        decision_status='REVIEW_REQUIRED' if missing else 'DOCUMENTED_INPUTS',
        automated_purchase_allowed=not missing and not result.get('legacy_calculation') and result.get('status')=='COMPLETE',
        qualification='Clasificación por industria publicada; evidencia fechada no equivale a validación independiente. No garantiza cobertura de todo emisor.')
