"""Two-page source-specific biological/clinical appendix with explicit gaps."""
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,PageBreak
from textwrap import wrap

def build_drug_report(research):
    out=BytesIO();styles=getSampleStyleSheet();styles['BodyText'].fontSize=10.5;styles['BodyText'].leading=15
    story=[]
    def p(text,kind='BodyText'):story.append(Paragraph(escape(str(text)),styles[kind]));story.append(Spacer(1,9))
    p('Anexo de investigación: '+research['drug'],'Title');p('Identidad, biología y química','Heading2')
    p(research['qualification']);p('Consulta: '+research['at'])
    chemistry=research.get('chemistry',{})
    for key in ('CID','MolecularFormula','MolecularWeight','IUPACName'):
        p(key+': '+str(chemistry.get(key,'No resuelto')))
    for key,title in [('mechanism_of_action','Mecanismo descrito en el etiquetado FDA'),('clinical_pharmacology','Farmacología clínica publicada')]:
        p(title,'Heading3');texts=research.get('label',{}).get(key,[])
        if texts:
            for text in texts:
                for paragraph in wrap(str(text),1200,break_long_words=False,replace_whitespace=False):p(paragraph)
        else:p('Sin texto publicado recuperado. No se infiere mecanismo ni eficacia a partir del nombre o fórmula.')
    story.append(PageBreak());p('Ensayos y lectura para valoración','Title')
    for row in research.get('studies',[]):
        p(str(row['id'])+' | '+', '.join(row['phases'])+' | '+str(row['status']),'Heading3')
        p(row['title']);p('Promotor: '+str(row['sponsor'])+'. Resultados registrados: '+str(row['has_results'])+'. '+row['source'])
    if not research.get('studies'):p('No se recuperaron ensayos. No se interpreta como ausencia de investigación.')
    p('Implicación financiera','Heading3');p('No se convierte fase clínica en probabilidad de éxito. El rNPV necesita comparador, endpoint, seguridad, prevalencia tratable, precio neto, costes, patentes, caja y dilución; cada hipótesis debe tener fuente. No se han generado flujos de ventas ni una aprobación ficticia.')
    for source in research['sources']:p(source['name']+' | '+source['status']+' | '+source['url'])
    for warning in research['warnings']:p(warning)
    SimpleDocTemplate(out,pagesize=A4,leftMargin=48,rightMargin=48,topMargin=48,bottomMargin=48).build(story)
    return out.getvalue()
