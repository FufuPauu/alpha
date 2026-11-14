"""Evidence-backed report synthesis, separate from optional generative opinion.

All numerical findings retain an evidence ID. Strategic statements below are
explicit analyst inferences/conditional actions, never invented industry facts.
"""
import math
from datetime import datetime
import re


def number(value):
    return value if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) else None


def value(period,key):
    item=period.get("values",{}).get(key,{})
    return number(item.get("value")) if isinstance(item,dict) else number(item)


def ratio(a,b):return a/b if number(a) is not None and number(b) not in (None,0) else None


def pct(value,digits=1):
    if number(value) is None:return "N/D"
    return f"{value*100:,.{digits}f}".replace(',','@').replace('.',',').replace('@','.')+'%'


def numeric_text(value,digits=2):
    return f"{value:,.{digits}f}".replace(',','@').replace('.',',').replace('@','.') if number(value) is not None else 'N/D'


def build_report_readiness(result):
    """Evidence availability for a report, never probability of model accuracy."""
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    profile=data.get("company_profile") or data.get("research_context",{}).get("profile") or {}
    context=data.get("research_context",{})
    statements=sorted(data.get("statements",[]),key=lambda r:r.get("period",""))
    criteria=[]
    def add(key,label,status,detail):criteria.append(dict(id=key,label=label,status=status,detail=detail))
    quote=result.get("quote_metadata") or data.get("quote_metadata",{})
    add("identity","Identidad y cotización fechada","AVAILABLE" if result.get("ticker") and data.get("currency",result.get("currency")) and number(result.get('price')) is not None and result['price']>0 and (quote.get("quote_time") or result.get("observed_at")) else "PARTIAL",
        "La referencia de mercado conserva su fecha; no es un precio refrescado al descargar.")
    coherent=False
    if len(statements)>=2:
        a,b=statements[-2:]
        try:coherent=bool(a.get("currency")) and a.get("currency")==b.get("currency") and 330<=(datetime.fromisoformat(b['period'])-datetime.fromisoformat(a['period'])).days<=380
        except (ValueError,KeyError,TypeError):pass
    add("accounts","Cuentas anuales comparables","AVAILABLE" if coherent else "PARTIAL" if statements else "MISSING",
        "Dos FY consecutivos, misma divisa; el detalle de origen permanece en el anexo.")
    add("business","Perfil del negocio","AVAILABLE" if (profile.get("description") or profile.get('longBusinessSummary')) and profile.get("industry") else "PARTIAL" if profile else "MISSING",
        "Perfil del proveedor. No sustituye segmentos, clientes, economía unitaria ni el informe anual.")
    assumptions=result.get("snapshot",{}).get("assumptions",{})
    forecast=data.get("forecast_basis",{})
    has_forecast=bool(result.get('layers',{}).get('2',{}).get('metrics',{}).get('scenarios') or result.get('layers',{}).get('2',{}).get('metrics',{}).get('residual_income'))
    add("forecasts","Proyección y supuestos trazables","AVAILABLE" if assumptions and has_forecast else "MISSING",
        "Supuestos explícitos del analista; la proyección no es una observación realizada ni requiere consenso para poder calcularse.")
    consensus_years=[y for y in forecast.get('years',[]) if y.get('estimate_date') and number(y.get('analyst_count')) is not None and y['analyst_count']>0]
    add("consensus","Consenso fechado y cobertura","AVAILABLE" if len(consensus_years)>=2 else "PARTIAL" if consensus_years else "MISSING",
        str(len(consensus_years))+" años con fecha y número de analistas. Consenso de ingresos no implica consenso de todos los conductores ni del terminal." if consensus_years else
        "Sin estimaciones de analistas fechadas suficientes. Se usan supuestos explícitos/históricos; no se presentan como consenso.")
    peers=result.get('layers',{}).get('1',{}).get('metrics',{}).get('comparables',[])
    sector=context.get('sector',{})
    add("industry","Sector y competidores","AVAILABLE" if len(peers)>=3 else "PARTIAL" if sector.get('status')=='OK' else "MISSING",
        "Grupo de al menos tres comparables" if len(peers)>=3 else "Falta un grupo de competidores verificado; un ETF sectorial solo describe mercado.")
    indicators=context.get('macro',{}).get('indicators',{})
    valid=[v for v in indicators.values() if isinstance(v,dict) and v.get('status')=='OK' and v.get('source') and (v.get('date') or v.get('period')) and number(v.get('value')) is not None]
    add("macro","Contexto macro fechado","AVAILABLE" if len(valid)>=2 else "PARTIAL" if valid else "MISSING",
        "Datos macro actuales/revisados; no son vintages point-in-time ni cubren todas las geografías del emisor.")
    failed=[v for v in result.get('checkpoints',[]) if v.get('status')=='FAIL']
    model_ok=all(result.get('layers',{}).get(str(k),{}).get('status')=='OK' for k in (2,3)) and number(result.get('final',{}).get('target_price')) is not None
    add("model","Modelo y controles aritméticos","AVAILABLE" if model_ok and not failed else "MISSING",
        "Identidades y consistencia interna; no verifican los hechos del proveedor ni el precio futuro.")
    strategy=data.get('strategy_evidence',[])
    add("strategy","Evidencia estratégica específica","AVAILABLE" if len(strategy)>=2 else "MISSING",
        "Faltan fuentes contrastadas de segmentos, posición competitiva y decisiones de inversión; DAFO/CAME se limitan a inferencias financieras.")
    covered=sum(c['status']=='AVAILABLE' for c in criteria);partial=sum(c['status']=='PARTIAL' for c in criteria)
    blocked=bool(failed) or not model_ok or bool(result.get('legacy_calculation')) or result.get('status') in {'PARTIAL','BLOCKED'}
    status='BLOCKED' if blocked else 'RESEARCH_DRAFT' if covered==len(criteria) else 'QUANTITATIVE_NOTE'
    label='Diagnóstico sin valoración utilizable' if blocked else 'Borrador de investigación' if status=='RESEARCH_DRAFT' else 'Nota cuantitativa - investigación parcial'
    missing=[c['label'] for c in criteria if c['status']!='AVAILABLE']
    warnings=[]
    if not coherent:warnings.append('La serie financiera no contiene dos FY consecutivos y comparables.')
    if not consensus_years:warnings.append('El forecast no contiene consenso fechado suficiente; revisar los supuestos históricos antes de interpretar el valor.')
    if len(peers)<3:warnings.append('El apartado sectorial no acredita una valoración relativa de competidores.')
    if len(strategy)<2:warnings.append('DAFO/CAME son inferencias financieras; falta contrastar una tesis comercial específica.')
    if len(valid)<2:warnings.append('Falta contexto macro suficiente con fecha y origen verificables.')
    return dict(status=status,label=label,covered=covered,partial=partial,total=len(criteria),criteria=criteria,missing=missing,warnings=warnings,
        next_steps=[c['detail'] for c in criteria if c['status']!='AVAILABLE'],
        summary=f"{covered}/{len(criteria)} bloques documentados y {partial} parciales. Cobertura de evidencia, no confianza predictiva.",
        definition="Disponibilidad de evidencia para el informe; no certificación de calidad, solvencia, rentabilidad ni probabilidad de acertar.")


def business_model_summary(data,bank=False):
    """Short source paraphrase and explicitly conditional economic channels."""
    profile=data.get("company_profile") or data.get("research_context",{}).get("profile") or {}
    text=str(profile.get('description') or profile.get('longBusinessSummary') or '').lower()
    industry=str(profile.get('industry') or '')
    activities=[]
    for pattern,label in [(r'smartphones?|iphone|personal computers|tablets|wearables','dispositivos electrónicos'),
        (r'electric vehicles|automobiles|automotive|vehicle manufacturing','vehículos y soluciones de movilidad'),
        (r'energy generation|energy storage|storage systems','generación y almacenamiento de energía'),
        (r'cloud|software|saas|applications','software y servicios digitales'),
        (r'banking|deposits|loans|commercial bank','intermediación y servicios financieros'),
        (r'semiconductor|graphics processing|gpu','componentes y plataformas de semiconductores'),
        (r'pharmaceutical|therapeutics|medicines','medicamentos y productos terapéuticos')]:
        if re.search(pattern,text):activities.append(label)
    activities=activities[:3]
    if bank:activities=['intermediación y servicios financieros']
    if activities:
        source_summary='El perfil recibido describe actividad en '+', '.join(activities)+'. La clasificación sectorial es '+str(profile.get('sector') or 'no disponible')+' y la industria declarada es '+(industry or 'no disponible')+'.'
    elif industry:
        source_summary='El proveedor clasifica al emisor en '+industry+'. La información recibida no permite separar con suficiente rigor productos, segmentos o recurrencia de ingresos.'
    else:source_summary='No hay perfil de negocio suficiente para identificar segmentos o fuentes de ingresos sin introducir supuestos no observados.'
    if bank:
        channels=[('Ingresos','Intereses y comisiones: contrastar mezcla, coste de depósitos y provisiones.'),('Capital','ROE, reparto y capital retenido determinan RI; depósitos no son deuda industrial.'),('Evidencia pendiente','CET1, calidad crediticia, coste del riesgo y exposición por geografía no se infieren del balance agregado.')]
    elif 'dispositivos electrónicos' in activities or 'vehículos y soluciones de movilidad' in activities:
        channels=[('Ingresos','Descomponer volumen, precio y mezcla; el dato agregado no identifica el crecimiento por producto.'),('Caja','Existencias, cobros y pagos pueden separar beneficio operativo y CFO; distinguir expansión y mantenimiento.'),('Inversión','La persistencia del margen exige coherencia con Capex y circulante; no capitalizar opcionalidad sin evidencia.')]
    else:
        channels=[('Ingresos','Separar crecimiento orgánico, precio, mezcla y perímetro antes de extrapolar.'),('Caja','Contrastar CFO, Capex y cambios de circulante; el crecimiento contable no garantiza caja.'),('Inversión','Vincular el margen estable al capital necesario y documentar las opciones de negocio no modeladas.')]
    return dict(summary=source_summary,activities=activities,channels=channels,source=profile.get('source'),
                qualification='Paráfrasis breve del perfil y canales económicos condicionados; no análisis de segmentos ni transcripción del proveedor.')


def build_research_brief(result):
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    a=result.get("snapshot",{}).get("assumptions",{})
    f=data.get("fundamentals",{})
    rows=sorted(data.get("statements",[]),key=lambda p:p.get("period",""))
    current=rows[-1] if rows else {};previous=rows[-2] if len(rows)>1 else {}
    l2=result.get("layers",{}).get("2",{}).get("metrics",{})
    capital=result.get("layers",{}).get("3",{}).get("metrics",{})
    bank=bool(l2.get("residual_income")) or f.get("report_type") in {"banking","insurance"}
    evidence={}
    amount_unit=('M ' if a.get('amount_unit')=='millions' else '')+str(result.get('currency') or 'moneda no declarada')
    share_unit=str(result.get('currency') or 'moneda no declarada')+'/acción'
    def add(label,amount,unit,source="Snapshot analizado",period=None):
        key=f"F{len(evidence)+1:02d}"
        evidence[key]=dict(label=label,value=amount,unit=unit,source=source,period=period)
        return key
    price=add("Precio de referencia",result.get("price"),share_unit,(result.get('quote_metadata') or data.get("quote_metadata",{})).get("source","Cotización capturada"),result.get("observed_at"))
    target=add("Valor condicionado del modelo",result.get("final",{}).get("target_price"),share_unit)
    revenue=value(current,"revenue")
    rev_id=add("Ingresos FY",revenue,amount_unit,"Estado anual seleccionado",current.get("period"))
    try:annual_pair=current.get('currency')==previous.get('currency') and 330<=(datetime.fromisoformat(current['period'])-datetime.fromisoformat(previous['period'])).days<=380
    except (ValueError,KeyError,TypeError):annual_pair=False
    growth=ratio(revenue,value(previous,"revenue")) if annual_pair else None
    growth=growth-1 if growth is not None else None
    growth_id=add("Cambio anual de ingresos",growth,"fraction","Dos estados anuales seleccionados",current.get("period"))
    margin=ratio(value(current,"ebit"),revenue)
    margin_id=add("Margen operativo FY",margin,"fraction","EBIT / ingresos reportados",current.get("period"))
    cfo=value(current,"operating_cashflow");capex=value(current,"capex")
    fcf=cfo-capex if cfo is not None and capex is not None else None
    fcf_id=add("CFO menos Capex FY",fcf,amount_unit,"Caja operativa menos inversión reportada; no FCFF",current.get("period"))
    debt=f.get("debt");cash=f.get("cash_and_liquid_investments",f.get("cash"))
    net=debt-cash if number(debt) is not None and number(cash) is not None else None
    debt_id=add("Deuda menos caja e inversiones líquidas",net,amount_unit,"Balance seleccionado; definición del proveedor",current.get("period"))
    discount=capital.get("ke") if bank else capital.get("wacc")
    rate_id=add("Ke" if bank else "WACC",discount,"fraction","Capa 3 / supuestos analista")
    terminal=l2.get("scenarios",{}).get("base",{}).get("terminal_share")
    terminal_id=add("Peso del terminal sobre EV",terminal,"fraction","DCF base; no probabilidad")
    roe_id=add("ROE FY",f.get("roe"),"fraction","NI común / patrimonio común medio",current.get("period"))
    shock=l2.get('shock_price');base_price=l2.get('base_price')
    shock_id=add('Valor con WACC +100 pb y g -50 pb',shock,share_unit,'Shock conjunto del mismo FCFF; sin probabilidad asignada')
    ni=value(current,'net_income');conversion=ratio(cfo,ni) if ni is not None and ni>0 else None
    conversion_id=add('CFO / beneficio neto FY',conversion,'ratio','Caja operativa / beneficio neto del mismo FY',current.get('period'))
    op=value(current,'ebit');da=value(current,'depreciation')
    ebitda=op+da if op is not None and da is not None else None
    leverage=ratio(net,ebitda) if number(ebitda) is not None and ebitda>0 else None
    leverage_id=add('Deuda neta / EBITDA FY',leverage,'ratio','Proxy con definición de deuda/caja declarada; no covenant',current.get('period'))
    facts=dict(revenue=revenue,revenue_growth=growth,operating_margin=margin,cfo=cfo,capex=capex,fcf=fcf,
               net_debt=net,terminal_share=terminal,discount_rate=discount,roe=f.get("roe"),bank=bank,
               fiscal_period=current.get("period"),cash_conversion=conversion,net_debt_ebitda=leverage,shock_price=shock,base_price=base_price,
               evidence_ids=dict(price=price,target=target,revenue=rev_id,growth=growth_id,margin=margin_id,fcf=fcf_id,debt=debt_id,discount=rate_id,terminal=terminal_id,roe=roe_id,shock=shock_id,conversion=conversion_id,leverage=leverage_id))
    strengths=[];weaknesses=[];opportunities=[];threats=[]
    def finding(text,refs,kind="Inferencia"):return dict(text=text,evidence=refs,kind=kind)
    if not bank and fcf is not None and fcf>0:
        strengths.append(finding("La caja operativa supera el Capex reportado; existe generación de caja después de esa inversión, antes de financiación y otros ajustes.",[fcf_id]))
    if margin is not None and margin>0:
        strengths.append(finding("El margen operativo es positivo ("+pct(margin)+"); el negocio cubre sus costes operativos bajo la definición del estado seleccionado.",[margin_id]))
    if bank and number(f.get("roe")) is not None and number(discount) is not None and f["roe"]>discount:
        strengths.append(finding("El ROE inicial supera Ke. El modelo RI reconoce un exceso de rentabilidad que se reduce durante la proyección.",[roe_id,rate_id]))
    if growth is not None and growth<0:
        weaknesses.append(finding("Los ingresos FY disminuyen "+pct(abs(growth))+"; comprobar volumen, precio y cambios de perímetro antes de extrapolar recuperación.",[growth_id]))
    if not bank and fcf is not None and fcf<=0:
        weaknesses.append(finding("CFO menos Capex no es positivo. Separar inversión de expansión, mantenimiento y movimientos de circulante para interpretar el consumo de caja.",[fcf_id]))
    if number(terminal) is not None and terminal>.65:
        weaknesses.append(finding("El terminal explica "+pct(terminal)+" del EV. La tesis depende mucho de rentabilidad y reinversión posteriores al horizonte explícito.",[terminal_id]))
    if leverage is not None and leverage>3 and not bank:
        weaknesses.append(finding("La deuda neta equivale a "+numeric_text(leverage,1)+" veces EBITDA FY. Esta señal de apalancamiento requiere contrastar vencimientos, liquidez y la definición de deuda; no demuestra por sí sola insolvencia.",[debt_id,leverage_id]))
    if not bank and conversion is not None and conversion<1 and ni>0:
        weaknesses.append(finding("El CFO representa "+numeric_text(conversion)+" veces el beneficio neto FY. Investigar devengos y circulante antes de concluir que el beneficio se convierte íntegramente en caja.",[conversion_id]))
    if growth is not None and growth>0:
        opportunities.append(finding("Mantener crecimiento sin deteriorar conversión de caja podría sostener el valor. Es una condición a contrastar, no una expansión sectorial demostrada.",[growth_id,fcf_id],"Escenario condicionado"))
    if margin is not None:
        opportunities.append(finding("Evaluar una mejora de margen junto con el Capex y el circulante necesarios. Una mejora aislada sin inversión coherente puede sobreestimar FCFF.",[margin_id,fcf_id],"Escenario condicionado"))
    if bank:
        opportunities.append(finding("La creación de valor exige ROE sostenible sobre Ke y reparto compatible con capital. No se infiere un exceso de ROE perpetuo.",[roe_id,rate_id],"Escenario condicionado"))
    if number(shock) is not None and number(base_price) is not None and base_price>0:
        change=shock/base_price-1
        threats.append(finding("El shock conjunto WACC +100 pb y g -50 pb lleva el valor base a "+numeric_text(shock)+" "+str(result.get('currency',''))+" ("+pct(change)+"). No se interpreta como probabilidad ni como previsión del precio.",[shock_id,rate_id],"Sensibilidad calculada"))
    else:threats.append(finding("El signo y tamaño del impacto de Ke/WACC deben leerse en la sensibilidad del modelo y dependen del patrón de flujos. No se atribuye una probabilidad al shock.",[rate_id,target],"Riesgo condicionado"))
    threats.append(finding("La cotización puede incorporar crecimiento, ventajas competitivas u opciones de negocio que el flujo explícito no captura. La brecha de precio exige evidencia adicional, no un ajuste automático del objetivo.",[price,target],"Riesgo de modelo"))
    if not strengths:strengths=[finding("No se afirma una fortaleza financiera con los datos disponibles. Completar flujos, rentabilidad y capital antes de formularla.",[rev_id],"Evidencia insuficiente")]
    if not weaknesses:weaknesses=[finding("No se ha aislado una debilidad cuantificada adicional; la ausencia de señal no certifica solvencia ni calidad de resultados.",[rev_id],"Evidencia insuficiente")]
    if not opportunities:opportunities=[finding("No se cuantifica una oportunidad sin datos de clientes, competencia o proyectos; recopilar fuentes específicas del sector.",[rev_id],"Evidencia insuficiente")]
    came=[dict(action="Corregir",objective="Reducir fragilidad de caja y supuestos",metric="CFO-Capex, margen y circulante",condition="Reconciliar cada conductor con FY y forecast; valorar por separado expansión y mantenimiento.",evidence=[fcf_id,margin_id]),
          dict(action="Afrontar",objective="Probar la resistencia de la tesis",metric="WACC/Ke y shocks operativos",condition="Repetir valoración con +100 pb de descuento y presiones de margen; revisar financiación sin probabilidades inventadas.",evidence=[rate_id,debt_id]),
          dict(action="Mantener",objective="Conservar lo que ya genera valor",metric="Conversión de caja o ROE-Ke",condition="Contrastar la persistencia con nuevos estados y no duplicar caja, deuda ni activos en el bridge.",evidence=[fcf_id,roe_id,rate_id]),
          dict(action="Explotar",objective="Investigar el potencial sin capitalizarlo por adelantado",metric="Crecimiento rentable y reinversión",condition="Exigir evidencia comercial y economía unitaria antes de incorporar opcionalidad, una prima sectorial o un múltiplo mayor.",evidence=[growth_id,margin_id,target])]
    if bank:
        came[0].update(objective="Conciliar rentabilidad, reparto y capital",metric="ROE, payout y book value común",condition="Reconciliar beneficio común y acciones medias FY. Contrastar provisiones y capital regulatorio antes de extrapolar el reparto.",evidence=[roe_id,rate_id])
        came[2].update(metric="ROE-Ke y capital retenido",condition="Verificar que la rentabilidad excede el coste de equity sin deteriorar la calidad crediticia ni el capital requerido.",evidence=[roe_id,rate_id])
    else:
        amount_scale=1e6 if a.get('amount_unit')=='absolute' else 1.
        came[0].update(objective="Conciliar el motor de caja del FY "+str(current.get('period','')),
            metric="CFO-Capex: "+(numeric_text(fcf/amount_scale,1)+' M' if fcf is not None else 'N/D')+" "+str(result.get('currency',''))+"; CFO/NI: "+(numeric_text(conversion)+'x' if conversion is not None else 'N/D'),
            condition="En la siguiente publicación, separar el cambio de circulante de la inversión de mantenimiento y expansión. Recalcular la caja con el mismo perímetro y divisa antes de cambiar el margen estable.",evidence=[fcf_id,conversion_id])
        if number(terminal) is not None:
            came[1].update(objective="Contrastar la dependencia terminal de "+pct(terminal),metric="PV terminal / EV; shock conjunto de descuento y g",
                condition="Comparar la revisión del plan operativo con el valor bajo shock. Si la brecha cambia por g o WACC sin nueva evidencia de caja, documentar que es un cambio de hipótesis y no una mejora del negocio.",evidence=[terminal_id,shock_id,rate_id])
        came[2].update(metric="Margen FY "+pct(margin)+"; crecimiento FY "+pct(growth),
            condition="Contrastar volumen, precio y mezcla por segmento en el próximo informe. Mantener una fortaleza financiera solo si el margen y la caja acompañan; un margen positivo no demuestra una ventaja competitiva.",evidence=[margin_id,growth_id,fcf_id])
    readiness=build_report_readiness(result)
    return dict(facts=facts,evidence=evidence,swot=dict(strengths=strengths[:2],weaknesses=weaknesses[:2],opportunities=opportunities[:2],threats=threats[:2]),came=came,
                readiness=readiness,business_model=business_model_summary(data,bank),
                qualification="Síntesis por reglas explícitas sobre hechos del snapshot. DAFO/CAME son inferencias condicionadas; no se presentan como opinión de un bot ni investigación sectorial independiente.")
