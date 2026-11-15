"""Evidence and mathematics supplement, using the same quality result as the UI."""
from io import BytesIO
import json
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate,Paragraph,Table,TableStyle,Spacer,PageBreak
from reports.visual_research_report import _fonts
from financial_core.business_quality import build_business_quality

LABELS={'PASS':'Supera umbral','FAIL':'No supera umbral','UNKNOWN':'Sin evidencia','REVIEW':'Revisar','COMPUTED':'Calculado parcial','NOT_APPLICABLE':'No aplicable'}

def supplement(result):
    _fonts();quality=build_business_quality(result);out=BytesIO();story=[]
    body=ParagraphStyle('BQ',fontName='FA-Regular',fontSize=10.5,leading=14,textColor=colors.HexColor('#162F43'),spaceAfter=8)
    heading=ParagraphStyle('BQTitle',parent=body,fontName='FA-Bold',fontSize=18,leading=23,spaceAfter=18)
    def p(text,style=body):
        text=str(text).replace('Δ','Cambio ').replace('Σ','Suma ')
        return Paragraph(escape(text),style)
    def page(title):
        if story:story.append(PageBreak())
        story.append(p(title,heading))
    def table(headers,rows,widths):
        cells=[[p(v) for v in headers]]+[[p(v if v is not None else 'N/D') for v in row] for row in rows]
        t=Table(cells,colWidths=widths,repeatRows=1,hAlign='LEFT');t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#E8EFF4')),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7),('LINEBELOW',(0,0),(-1,-1),.3,colors.HexColor('#DCE4E9'))]));story.append(t)
    page('Calidad empresarial y decisión del gestor')
    s=quality['summary'];story.extend([p(result.get('ticker','')+' | Modelo '+quality['version']),p(f"{s['known']} / {s['applicable']} criterios aplicables con cálculo disponible ({s['coverage']:.1%}). {s['passes']} superan un umbral concreto. No es una probabilidad de acierto."),p('Decisión: investigación pendiente. No se fuerza una compra por completar cuotas geográficas o de estilo.')])
    tier=result.get('research_validation',{})
    labels={'PROVISIONAL':'Candidata provisional','VALIDATED':'Tesis validada documentalmente por el revisor','BLOCKED':'Bloqueada por controles'}
    story.append(p('Estado: '+labels.get(tier.get('status'),'Revisión pendiente')+'. No supone ejecución ni aprobación automática de compra.'))
    inputs=result.get('data') or result.get('snapshot',{}).get('data',{})
    premium=inputs.get('equity_premium_input') or {}
    if premium:
        story.append(p('Coste de equity: Rf + beta × ERP maduro + prima país (una vez). ERP maduro: '+format(premium['mature_erp'],'.2%')+'; prima país: '+format(premium['country_risk_premium'],'.2%')+'. País: '+str(premium.get('country') or 'supuesto manual')+'. Publicación: '+str(premium.get('publication_date') or 'sin fecha de mercado')+'. Fuente: '+str(premium.get('source'))))
    if tier.get('accepted_limits'):story.append(p('Límites aceptados por '+str(tier.get('reviewer'))+': '+str(tier['accepted_limits'])))
    table(['Bloque','Con cálculo','Carencias'],[(label,str(sum(r['status'] in {'PASS','FAIL','COMPUTED'} for r in quality['criteria'] if r['id'].startswith(prefix))),str(sum(r['status'] in {'UNKNOWN','REVIEW'} for r in quality['criteria'] if r['id'].startswith(prefix)))) for prefix,label in [('Q','32 criterios de negocio'),('A','15 pilares cuantitativos'),('S','15 juicios cualitativos')]],[220,100,179])
    story.extend(p(v) for v in quality['definitions']);story.append(p('Críticos pendientes: '+', '.join(s['critical_pending'])))
    if quality['annual_history']:page('Capital, caja y coherencia de los periodos')
    story.extend(p(v) for v in ['NOPAT = EBIT × (1 − impuesto / beneficio antes de impuestos), únicamente con tasa reportada utilizable.','IC = deuda + patrimonio consolidado − efectivo. Si solo consta patrimonio común se requieren también los minoritarios. ROIC = NOPAT / promedio del IC de apertura y cierre positivo.','ROIIC a 3/5 años = ΔNOPAT / ΔIC entre extremos; no se anualiza ese cociente. ΔIC no positivo o casi cero deja el resultado sin interpretar.','FCF de caja = CFO − Capex. La comparación de cinco años usa sumas de flujos y beneficios, no la media de cinco cocientes.','CFO − Capex − SBC es diagnóstico económico del accionista. No se resta de nuevo al FCFF si el gasto ya está reconocido en EBIT.','Margen de seguridad = 1 − precio / valor base. No coincide con upside = valor / precio − 1.'])
    hist=quality['annual_history'][-6:]
    scale=1e6 if result.get('snapshot',{}).get('assumptions',{}).get('amount_unit')=='absolute' else 1
    def amount(value):return f'{value/scale:,.2f}' if value is not None else 'N/D'
    table(['FY','NOPAT (M)','IC (M)','ROIC'],[(r['period'],amount(r['nopat']),amount(r['invested_capital']),f"{r['roic']:.2%}" if r['roic'] is not None else 'N/D') for r in hist],[100,133,133,133])
    data=result.get('data') or result.get('snapshot',{}).get('data',{})
    story.append(p('Tabla expresada en millones de '+str(data.get('financial_currency',result.get('currency','')))+'. Años consecutivos y moneda común exigidos; los ratios no dependen de la escala.'))
    for key in ('roiic_3y','roiic_5y'):
        row=quality['metrics'][key];story.append(p('ROIIC a '+key[6]+' años: '+(format(row['value'],'.2%') if row['value'] is not None else 'N/D')+'. '+row['definition']))
    group=[r for r in quality['criteria'] if r['status'] not in {'UNKNOWN','NOT_APPLICABLE'}]
    for offset in range(0,len(group),6):
            page('Cálculos y evidencias disponibles | '+str(offset+1)+'-'+str(min(offset+6,len(group))))
            rows=[]
            def show(value):
                if value is None:return 'N/D'
                if isinstance(value,bool):return 'Sí' if value else 'No'
                if isinstance(value,float):return format(value,'.5g')
                if isinstance(value,dict):return '; '.join(str(k)+' = '+show(v) for k,v in value.items() if k not in {'definition','qualification'})
                if isinstance(value,list):return '; '.join(show(v) for v in value)
                return str(value)
            for r in group[offset:offset+6]:
                value=show(r['value']) if r['value'] is not None else ''
                detail=('Resultado: '+value[:125]+'. ' if value else '')+r['definition']
                rows.append([r['id'],r['label'],LABELS[r['status']],detail[:240]+('… Ver JSON para detalle completo.' if len(detail)>240 else '')])
            table(['ID','Criterio','Estado','Cálculo / alcance'],rows,[35,130,80,254])
    reviews=[r for r in quality['criteria'] if r.get('analyst_evidence')]
    if reviews:
        page('Interpretaciones aportadas y contraevidencia')
        for row in reviews[:3]:
            e=row['analyst_evidence'];story.extend([p(row['id']+' - '+row['label']),p('Opinión no verificada. Fuente: '+str(e['source'])+' | '+str(e['date'])),p(str(e['claim'])[:600]),p('Contraevidencia: '+str(e.get('counterevidence','Pendiente'))[:400])])
        story.append(p('El detalle íntegro de todas las revisiones se conserva en el JSON; no cambia los flujos ni el precio del modelo.'))
    page('Cobertura pendiente y criterios no aplicables')
    story.append(p('Los siguientes requisitos aún no cuentan con evidencia suficiente. Se presentan de forma compacta, sin rellenar páginas con supuestos repetidos ni convertir ausencia de datos en aprobación.'))
    pending=[r for r in quality['criteria'] if r['status'] in {'UNKNOWN','NOT_APPLICABLE'}]
    table(['ID','Requisito','Estado'],[(r['id'],r['label'],LABELS[r['status']]) for r in pending],[45,340,114])
    page('Trazabilidad y trabajo pendiente')
    sources=list(dict.fromkeys(source for row in quality['criteria'] for source in row['sources']))
    for source in sources[:12]:story.append(p(source))
    story.extend(p(v) for v in ['Cada criterio conserva periodos, fuentes y definición en el JSON exportado. Los umbrales son una política explícita de investigación, no una calibración universal.','Datos trimestrales, desglose de mantenimiento, cohortes, covenants, segmentos, contratos y entrevistas no se fabrican a partir del agregado anual.','El apartado subjetivo exige hechos, interpretación, contraevidencia y condición que invalidaría la tesis. No se atribuyen entrevistas, observaciones de tono ni visitas que no hayan ocurrido.','La falta de dato no se convierte en cero, ni una revisión en una aprobación. Las cuotas 60/30/10 y 60/20/20 no justifican saltarse estos controles.'])
    def footer(canvas,doc):
        canvas.setFont('FA-Regular',8);canvas.drawString(48,27,'Snapshot '+str(result.get('generated_at',''))[:10]+' | Calidad empresarial | '+str(doc.page))
    SimpleDocTemplate(out,pagesize=A4,leftMargin=48,rightMargin=48,topMargin=45,bottomMargin=50).build(story,onFirstPage=footer,onLaterPages=footer)
    return out.getvalue()
