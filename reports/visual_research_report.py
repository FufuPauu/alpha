"""Fourteen-page visual equity research synthesis plus a separate raw appendix.

No network calls, invented sector facts, text shrinking or independent valuation
engine. Every chart uses the canonical captured result and declared assumptions.
"""
from datetime import datetime
from io import BytesIO
import math
from pathlib import Path
from threading import RLock
from xml.sax.saxutils import escape

import numpy as np
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, PageBreak

from reports.research_brief import build_research_brief,build_report_readiness,number,value,ratio,pct

WIDTH,HEIGHT=A4
LEFT=48
CONTENT=WIDTH-LEFT*2
INK=colors.HexColor("#162F43")
MUTED=colors.HexColor("#566779")
GOLD=colors.HexColor("#BD8531")
TEAL=colors.HexColor("#178073")
BLUE=colors.HexColor("#416C9A")
RED=colors.HexColor("#B45958")
LINE=colors.HexColor("#DCE4E9")
PALE=colors.HexColor("#F3F6F8")
_LOCK=RLock()


def _fonts():
    with _LOCK:
        if "FA-Regular" not in pdfmetrics.getRegisteredFontNames():
            # Use the same distributable font metrics on Windows/Linux/CI.
            import reportlab
            folder=Path(reportlab.__file__).parent/"fonts"
            paths=(folder/"Vera.ttf",folder/"VeraBd.ttf",folder/"VeraIt.ttf")
            for name,path in zip(("FA-Regular","FA-Bold","FA-Italic"),paths):pdfmetrics.registerFont(TTFont(name,str(path)))
            pdfmetrics.registerFontFamily("FA-Regular",normal="FA-Regular",bold="FA-Bold",italic="FA-Italic",boldItalic="FA-Bold")


def _text(value):
    if value is None:return "N/D"
    return str(value).replace("\u2011","-").replace("\u2013","-").replace("\u2014","-")


def fmt(value,digits=2):
    return f"{value:,.{digits}f}".replace(',','@').replace('.',',').replace('@','.') if number(value) is not None else "N/D"


def _money(value,scale=1e6,digits=1):return fmt(value/scale,digits) if number(value) is not None else "N/D"


def _signed_money(value,scale=1e6):
    if number(value) is None:return 'N/D'
    return ('+ ' if value>=0 else '- ')+_money(abs(value),scale)


def _metric(result,k):return result.get("layers",{}).get(str(k),{}).get("metrics",{})


def _short(text,length=160):
    text=_text(text)
    return text if len(text)<=length else text[:length].rsplit(" ",1)[0]+"..."


def status_label(status):
    return {"REVIEW_REQUIRED":"Revisión necesaria","MODEL_ESTIMATE":"Estimación condicionada","INCOMPLETE_ANALYSIS":"Evidencia incompleta",
        "BLOCKED_BY_CHECKS":"Valoración bloqueada","OK":"Calculado","PASS":"Comprobado","WARNING":"Revisar","FAIL":"No supera control",
        "SKIPPED":"Sin datos para el método","UNAVAILABLE":"No disponible","STALE":"Referencia antigua","DATED_ANNUAL":"FY fechado",
        "historical_bootstrap":"Bootstrap histórico","student_t":"Student-t","normal":"Normal","True":"Sí","False":"No","PARTIAL":"Incompleto","APORTADO":"Aportado"}.get(str(status),str(status))


def source_label(source_id):
    name=str(source_id or 'Snapshot')
    for prefix,label in [('FINANCIAL_HUB','Financial Hub'),('YAHOO','Yahoo Finance'),('FRED','FRED / fuente primaria'),('ECB','BCE'),('SEC','SEC')]:
        if name.upper().startswith(prefix):return label
    return name.replace('_',' ').capitalize()


class Book:
    def __init__(self,result,total=14):
        _fonts();self.result=result;self.total=total;self.buffer=BytesIO();self.number=0
        self.canvas=Canvas(self.buffer,pagesize=A4,pageCompression=1)
        self.canvas.setTitle("Finding Alphas | "+result.get("ticker","")+" | Síntesis de investigación")
        self.canvas.setAuthor("Finding Alphas")
        self.body=ParagraphStyle("ReportBody",fontName="FA-Regular",fontSize=10.5,leading=15,textColor=INK)
        self.small=ParagraphStyle("ReportNote",fontName="FA-Regular",fontSize=9.2,leading=12,textColor=MUTED)
        self.cell=ParagraphStyle("ReportCell",fontName="FA-Regular",fontSize=10,leading=13,textColor=INK)
        self.y=0

    def start(self,title,subtitle="",category="EQUITY RESEARCH"):
        if self.number:self._end()
        self.number+=1;c=self.canvas
        c.setFillColor(GOLD);c.setFont("FA-Bold",9);c.drawString(LEFT,HEIGHT-36,"FINDING ALPHAS / "+category)
        c.setFont("FA-Regular",9);c.setFillColor(MUTED);c.drawRightString(WIDTH-LEFT,HEIGHT-36,self.result.get("ticker","")+"  |  "+self.result.get("currency","")+"  |  "+str(self.result.get("generated_at",""))[:10])
        c.setFillColor(INK);c.setFont("FA-Bold",23);c.drawString(LEFT,HEIGHT-71,title)
        c.setStrokeColor(LINE);c.setLineWidth(.6);c.line(LEFT,HEIGHT-85,WIDTH-LEFT,HEIGHT-85)
        self.y=HEIGHT-105
        if subtitle:self.p(subtitle,max_h=45,small=True);self.y-=6
        if self.result.get("mode")=="illustrative":self.callout("EJEMPLO ILUSTRATIVO. No son observaciones de mercado.",tone=GOLD)

    def _end(self):
        if self.y<48:raise ValueError(f"PDF layout overflow on page {self.number}: y={self.y:.1f}")
        c=self.canvas;c.setStrokeColor(LINE);c.line(LEFT,42,WIDTH-LEFT,42)
        c.setFillColor(MUTED);c.setFont("FA-Regular",8)
        data=self.result.get('data') or self.result.get('snapshot',{}).get('data',{})
        company=data.get('company') or self.result.get('snapshot',{}).get('assumptions',{}).get('company') or self.result.get('ticker','')
        c.drawString(LEFT,28,_short(company,36)+" | Snapshot "+str(self.result.get('generated_at',''))[:10]+" | Evidencia e hipótesis")
        c.drawRightString(WIDTH-LEFT,28,f"{self.number} / {self.total}")
        c.showPage()

    def finish(self):
        self._end();self.canvas.save();return self.buffer.getvalue()

    def paragraph(self,text,x,top,width,*,small=False,max_h=None,raw=False):
        style=self.small if small else self.body
        plain=_text(text);content=plain if raw else escape(plain).replace('\n','<br/>')
        paragraph=Paragraph(content,style);_,height=paragraph.wrap(width,1000)
        if max_h is not None and height>max_h:
            if raw:raise ValueError("Controlled report paragraph exceeds its layout budget")
            words=plain.split()
            while words and height>max_h:
                words=words[:-1];paragraph=Paragraph(escape(" ".join(words))+"...",style);_,height=paragraph.wrap(width,1000)
        paragraph.drawOn(self.canvas,x,top-height)
        return top-height

    def p(self,text,*,small=False,max_h=None,raw=False):
        self.y=self.paragraph(text,LEFT,self.y,CONTENT,small=small,max_h=max_h,raw=raw)-10

    def section(self,title):
        self.y-=6;self.canvas.setFillColor(GOLD);self.canvas.rect(LEFT,self.y-13,3,13,fill=1,stroke=0)
        section_style=ParagraphStyle('Section',fontName='FA-Bold',fontSize=12,leading=15,textColor=INK)
        para=Paragraph(escape(_text(title)),section_style);_,height=para.wrap(CONTENT-12,1000)
        para.drawOn(self.canvas,LEFT+12,self.y-height+2);self.y-=max(30,height+15)

    def callout(self,text,tone=TEAL):
        para=Paragraph(escape(_text(text)).replace('\n','<br/>'),self.body);_,h=para.wrap(CONTENT-24,1000)
        self.canvas.setFillColor(PALE);self.canvas.roundRect(LEFT,self.y-h-20,CONTENT,h+20,5,fill=1,stroke=0)
        self.canvas.setFillColor(tone);self.canvas.rect(LEFT,self.y-h-20,3,h+20,fill=1,stroke=0)
        para.drawOn(self.canvas,LEFT+12,self.y-h-10);self.y-=h+32

    def cards(self,items):
        gap=10;w=(CONTENT-gap*(len(items)-1))/len(items);top=self.y
        for i,(label,val,note) in enumerate(items):
            x=LEFT+i*(w+gap);c=self.canvas;c.setFillColor(PALE);c.roundRect(x,top-91,w,91,5,fill=1,stroke=0)
            self.paragraph(label,x+10,top-10,w-20,small=True,max_h=24)
            value_text=_short(val,18)
            value_size=min(21,max(13,(w-20)/max(pdfmetrics.stringWidth(value_text,"FA-Bold",1),1)))
            c.setFillColor(INK);c.setFont("FA-Bold",value_size);c.drawString(x+10,top-53,value_text)
            self.paragraph(note,x+10,top-66,w-20,small=True,max_h=24)
        self.y-=105

    def table(self,headers,rows,widths=None,*,max_rows=12):
        widths=widths or [CONTENT/len(headers)]*len(headers)
        cells=[[Paragraph("<b>"+escape(_text(v))+"</b>",self.cell) for v in headers]]
        cells += [[Paragraph(escape(_text(v)),self.cell) for v in row] for row in list(rows)[:max_rows]]
        t=Table(cells,colWidths=widths,hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#EAF0F4")),("TEXTCOLOR",(0,0),(-1,-1),INK),
            ("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),
            ("TOPPADDING",(0,0),(-1,-1),7),("BOTTOMPADDING",(0,0),(-1,-1),7),("LINEBELOW",(0,0),(-1,-1),.35,LINE)]))
        _,h=t.wrap(CONTENT,1000)
        if self.y-h<48:raise ValueError(f"PDF table overflows page {self.number}: {self.y-h:.1f}")
        t.drawOn(self.canvas,LEFT,self.y-h);self.y-=h+14

    def bars(self,labels,values,*,height=168,unit="",reference=None):
        pairs=[(_text(label),float(v)) for label,v in zip(labels,values) if number(v) is not None][:7]
        if not pairs:self.callout("El snapshot no contiene observaciones para representar este gráfico.",GOLD);return
        height=min(height,max(90,28*len(pairs)+38))
        top=self.y;x0=LEFT+132;plot_w=CONTENT-194
        lo=min(0.,min(v for _,v in pairs));hi=max(0.,max(v for _,v in pairs))
        if reference is not None and number(reference) is not None:lo=min(lo,reference);hi=max(hi,reference)
        span=hi-lo or 1.;zero=x0+(0-lo)/span*plot_w
        self.canvas.setStrokeColor(LINE);self.canvas.line(zero,top-12,zero,top-height+25)
        step=min(27,(height-35)/len(pairs))
        for i,(label,v) in enumerate(pairs):
            y=top-20-i*step;end=x0+(v-lo)/span*plot_w;c=self.canvas
            c.setFont("FA-Regular",10);c.setFillColor(INK);c.drawString(LEFT,y-3,_short(label,24))
            c.setFillColor(TEAL if v>=0 else RED);c.rect(min(zero,end),y-7,abs(end-zero),14,fill=1,stroke=0)
            c.setFillColor(INK);c.setFont("FA-Bold",9.5);c.drawRightString(WIDTH-LEFT,y-3,fmt(v,1))
        if reference is not None and number(reference) is not None:
            mark=x0+(reference-lo)/span*plot_w;c=self.canvas;c.setStrokeColor(GOLD);c.setDash(3,2);c.line(mark,top-8,mark,top-height+25);c.setDash()
        self.canvas.setFont("FA-Regular",9);self.canvas.setFillColor(MUTED);self.canvas.drawString(x0,top-height+7,unit)
        self.y-=height

    def line(self,labels,series,*,height=190,unit="",zero=False):
        clean=[]
        for name,values in series:
            points=[(i,float(v)) for i,v in enumerate(values) if number(v) is not None]
            if points:clean.append((name,points))
        if not clean:self.callout("Sin serie temporal suficientemente documentada para este gráfico.",GOLD);return
        c=self.canvas;top=self.y;x=LEFT+53;y=top-height+30;pw=CONTENT-69;ph=height-64
        all_values=[v for _,p in clean for _,v in p];lo=min(all_values);hi=max(all_values)
        positive_only=lo>=0;negative_only=hi<=0
        if zero:lo=min(0,lo);hi=max(0,hi)
        pad=max((hi-lo)*.08,abs(hi)*.02,1e-8);lo-=pad;hi+=pad
        if zero and positive_only:lo=0.
        if zero and negative_only:hi=0.
        c.setFont("FA-Regular",9)
        for t in (0,.5,1):
            yy=y+t*ph;c.setStrokeColor(LINE);c.line(x,yy,x+pw,yy);c.setFillColor(MUTED);c.drawRightString(x-7,yy-3,fmt(lo+t*(hi-lo),1))
        palette=(BLUE,TEAL,GOLD,RED)
        for j,(name,points) in enumerate(clean):
            c.setStrokeColor(palette[j%4]);c.setLineWidth(2);path=c.beginPath()
            for k,(i,v) in enumerate(points):
                xx=x+pw*i/max(len(labels)-1,1);yy=y+(v-lo)/(hi-lo)*ph
                (path.moveTo if k==0 else path.lineTo)(xx,yy)
            c.drawPath(path);c.setFillColor(palette[j%4]);c.rect(x+j*145,top-9,12,3,fill=1,stroke=0);c.setFillColor(INK);c.drawString(x+18+j*145,top-12,_short(name,23))
        for index in sorted({0,len(labels)//2,len(labels)-1}):
            if labels:c.drawCentredString(x+pw*index/max(len(labels)-1,1),y-15,_short(labels[index],12))
        c.setFillColor(MUTED);c.drawString(LEFT,top-height+2,unit);self.y-=height+10

    def heatmap(self,sensitivity):
        rates=sensitivity.get("wacc",[]);growth=sensitivity.get("growth",[]);matrix=sensitivity.get("prices",[])
        if not rates or not growth or not matrix:self.callout("No hay matriz de sensibilidad calculada para este modelo.",GOLD);return
        ri=np.unique(np.linspace(0,len(rates)-1,min(5,len(rates))).astype(int));gi=np.unique(np.linspace(0,len(growth)-1,min(5,len(growth))).astype(int))
        vals=[matrix[i][j] for i in ri for j in gi if i<len(matrix) and j<len(matrix[i]) and number(matrix[i][j]) is not None]
        low=min(vals) if vals else 0;high=max(vals) if vals else 1;cw=(CONTENT-80)/len(gi);rh=29;top=self.y
        self.canvas.setFont("FA-Regular",9.5);self.canvas.setFillColor(MUTED);self.canvas.drawString(LEFT,top-12,"WACC / g")
        for k,j in enumerate(gi):self.canvas.drawCentredString(LEFT+80+(k+.5)*cw,top-12,pct(growth[j]))
        for k,i in enumerate(ri):
            yy=top-27-k*rh;self.canvas.setFillColor(MUTED);self.canvas.drawString(LEFT,yy-17,pct(rates[i]))
            for n,j in enumerate(gi):
                v=matrix[i][j];t=(v-low)/(high-low or 1) if number(v) is not None else .5
                color=colors.Color(.96-.64*t,.93-.38*t,.89-.34*t) if number(v) is not None else PALE
                self.canvas.setFillColor(color);self.canvas.rect(LEFT+80+n*cw,yy-rh+2,cw-2,rh-2,fill=1,stroke=0)
                self.canvas.setFillColor(INK if t<.65 else colors.white);self.canvas.drawCentredString(LEFT+80+(n+.5)*cw,yy-17,fmt(v,1))
        self.y-=27+len(ri)*rh+17

    def histogram(self,samples,spot):
        values=np.asarray([v for v in samples if number(v) is not None],float)
        if len(values)<2:self.callout("Monte Carlo no ejecutado o sin muestra publicable; no se sustituye por una distribución inventada.",GOLD);return
        lo,hi=np.quantile(values,[.01,.99]);hi=max(hi,lo+max(abs(lo)*.01,1.))
        count,edges=np.histogram(values,bins=np.linspace(lo,hi,29));top=self.y;x=LEFT+30;y=top-145;pw=CONTENT-50;ph=115
        c=self.canvas;c.setStrokeColor(LINE);c.line(x,y,x+pw,y)
        for i,amount in enumerate(count):
            c.setFillColor(BLUE);c.rect(x+i*pw/len(count),y,pw/len(count)-1,ph*amount/max(count.max(),1),fill=1,stroke=0)
        if number(spot) is not None and lo<=spot<=hi:
            xx=x+(spot-lo)/(hi-lo)*pw;c.setStrokeColor(RED);c.setLineWidth(1.5);c.line(xx,y,xx,y+ph+9)
        c.setFillColor(MUTED);c.setFont("FA-Regular",9);c.drawString(x,y-16,fmt(lo));c.drawRightString(x+pw,y-16,fmt(hi));c.drawString(x,top-8,"Frecuencia de simulaciones / valor por acción")
        c.drawRightString(x-4,y+ph-3,fmt(int(count.max()),0));c.drawRightString(x-4,y-3,'0')
        self.y-=180


def _profile(data):
    context=data.get("research_context",{})
    profile=data.get("company_profile") or context.get("profile") or {}
    identity=data.get("identity",{});classification=identity.get("classification",{})
    return dict(name=data.get("company") or identity.get("name"),description=profile.get("description") or profile.get("longBusinessSummary"),
                sector=profile.get("sector") or data.get("fundamentals",{}).get("sector") or classification.get("sector"),
                industry=profile.get("industry") or classification.get("industry"),country=profile.get("country") or identity.get("country"),
                employees=profile.get("employees"),website=profile.get("website"),source=profile.get("source"),observed_at=profile.get("observed_at"))


def _sector_series(data,sector):
    history=sector.get('history',[])
    proxy={p.get('date'):p.get('close') for p in history if p.get('date') and number(p.get('close')) not in (None,0)}
    company={p.get('date'):p.get('close') for p in data.get('price_history',[]) if p.get('date') and number(p.get('close')) not in (None,0)}
    common=sorted(set(proxy)&set(company))[-252:] if data.get('currency')=='USD' else []
    if len(common)>=60:
        return common,[('Empresa (base 100)',[100*company[d]/company[common[0]] for d in common]),(sector.get('ticker','Proxy')+' (base 100)',[100*proxy[d]/proxy[common[0]] for d in common])]
    dates=sorted(proxy)[-252:]
    return dates,[(sector.get('ticker','Proxy')+' (base 100)',[100*proxy[d]/proxy[dates[0]] for d in dates])] if dates else []


def _partial_report(result):
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    history=data.get("price_history",[]);checks=result.get('checkpoints',[])
    b=Book(result,1+bool(history)+bool(checks));b.start("Diagnóstico de cobertura",category="DATOS Y CONTROLES")
    b.callout("No se emite una valoración empresarial: el modelo no dispone de evidencia suficiente o está bloqueado.",GOLD)
    b.p(result.get("reason") or result.get("coverage",{}).get("summary") or "Revisar las dependencias y los controles antes de concluir.")
    b.cards([("Instrumento",result.get("ticker","N/D"),"Identidad capturada"),("Precio",fmt(result.get("price")),result.get("currency","")),("Estado",status_label(result.get("status","PARTIAL")),"No es un rating")])
    b.section("Qué falta")
    coverage=result.get('coverage',{}).get('layers',[])
    if coverage:b.table(["Método","Estado","Dependencia"],[("Capa "+str(r.get("layer")),status_label(r.get("status")),_short(r.get("reason"),90)) for r in coverage][:5],widths=[65,100,CONTENT-165])
    else:
        readiness=build_report_readiness(result)
        b.table(['Bloque de evidencia','Cobertura'],[(c['label'],'Parcial' if c['status']=='PARTIAL' else 'Pendiente') for c in readiness['criteria'] if c['status']!='AVAILABLE'][:5],widths=[CONTENT-95,95])
    b.p("Los precios disponibles no sustituyen cuentas FY. El Excel de datos y el JSON conservan las observaciones y dependencias completas; no hay objetivo ni recomendación de inversión en este diagnóstico.",small=True,max_h=60)
    if history:
        b.start("Observaciones disponibles")
        b.line([p.get("date","") for p in history],[('Cierre observado',[p.get("close") for p in history])],height=240,unit=result.get("currency",""))
        b.p("El histórico describe precios observados. No acredita por sí solo EBIT, deuda, acciones, crecimiento futuro o valor terminal.")
        b.table(["Dato","Cobertura"],[("Estados anuales",str(len(data.get("statements",[])))),("Histórico fechado",str(len(history))),('Cotización',status_label(data.get('quote_quality',{}).get('status','N/D')))])
    if checks:
        b.start("Controles y siguiente revisión")
        b.table(["Control","Estado","Detalle"],[(c.get("check"),status_label(c.get("status")),_short(c.get("detail"),95)) for c in checks][:7],widths=[145,85,CONTENT-230])
        b.callout("Completar las dependencias y resolver los controles antes de valorar. El Excel y el JSON conservan el detalle completo.")
    return b.finish()


def build_layer_report(result):
    """14 synthesis pages for a completed model; 1-3 diagnostic pages otherwise."""
    data=result.get("data") or result.get("snapshot",{}).get("data",{})
    a=result.get("snapshot",{}).get("assumptions",{})
    l2=_metric(result,2);capital=_metric(result,3);mc=_metric(result,4);final=result.get("final",{})
    if not a or not l2 or result.get("status") in {"PARTIAL","BLOCKED"}:return _partial_report(result)
    brief=build_research_brief(result);facts=brief["facts"];ev=brief["evidence"];bank=facts["bank"]
    profile=_profile(data);currency=result.get("currency","");scale=1e6 if a.get("amount_unit")=="absolute" else 1.
    money=lambda amount,digits=1:_money(amount,scale,digits)
    statements=sorted(data.get("statements",[]),key=lambda p:p.get("period",""))[-5:]
    years=[r.get("period","")[:4] for r in statements]
    cases=l2.get("scenarios",{});base=cases.get("base",{});ri=l2.get("residual_income",{})
    b=Book(result,14)
    # 01 - Executive synthesis.
    b.start("Resumen ejecutivo",profile.get("name") or a.get("company") or result.get("ticker",""),"SÍNTESIS / 01")
    readiness=brief['readiness']
    b.cards([("Precio observado",fmt(result.get("price")),currency),("Valor del modelo",fmt(final.get("target_price")),"Condicionado a supuestos"),("Brecha vs mercado",pct(final.get("upside")),"No es retorno previsto"),("Evidencia documentada",f"{readiness['covered']}/{readiness['total']}","Disponibilidad, no probabilidad")])
    passed=result.get('business_quality',{}).get('summary',{}).get('documented_passes',0)
    b.p('<b>'+str(passed)+' criterios PASS documentados.</b> '+escape(readiness['label'])+'. Valor condicionado; no recomendación. La selección exige solidez y controles, no un corte de 29.',small=True,raw=True,max_h=34)
    direction="inferior" if number(final.get("upside")) is not None and final["upside"]<0 else "superior"
    b.callout("El valor condicionado del modelo es "+direction+" al precio capturado. La conclusión depende de los flujos, la reinversión y la tasa de descuento; no demuestra que el mercado esté equivocado.")
    b.section("Valoración por método")
    candidates=[("Precio observado",result.get("price"))]+[("RI" if bank else "FCFF base",ri.get("target_price") if bank else l2.get("base_price"))]
    if l2.get("ddm"):candidates.append(("DDM",l2["ddm"].get("target_price")))
    if _metric(result,1).get("valuations"):candidates.append(("Múltiplos",result['layers']['1'].get('target_price')))
    b.bars([x[0] for x in candidates],[x[1] for x in candidates],height=100,unit=currency+" por acción")
    b.section("Tres lecturas prioritarias")
    readings=[("Negocio y caja",("ROE inicial "+pct(facts['roe'])+" frente a Ke "+pct(facts['discount_rate'])) if bank else ("Margen operativo FY "+pct(facts['operating_margin'])+"; CFO-Capex "+money(facts['fcf'])+" M "+currency)),
              ("Fragilidad",("El exceso de ROE converge a cero en RI; no se perpetúa una ventaja sin evidencia.") if bank else ("Peso terminal sobre EV: "+pct(facts['terminal_share'])+". El horizonte lejano puede dominar la tasación.")),
              ("Decisión de investigación",status_label(final.get("decision_status","Revisar cobertura, fuentes y escenarios antes de concluir.")))]
    b.table(["Eje","Síntesis"],readings,widths=[130,CONTENT-130])
    quote=data.get('quote_quality',{}).get('as_of') or result.get('quote_metadata',{}).get('quote_time') or result.get('observed_at')
    b.p("Base financiera FY "+str(facts.get('fiscal_period') or 'N/D')+" | Observación de precio: "+str(quote)+". No se actualizan datos al exportar.",small=True,max_h=38)
    b.p("Mapa de lectura: tesis p.2 | negocio p.3 | entorno p.4-5 | finanzas p.6-7 | modelo p.8-11 | DAFO/CAME p.12-13.",small=True,max_h=25)
    # 02 - Thesis and expectations.
    b.start("Tesis y expectativas implícitas","La brecha con el mercado se investiga; no se corrige forzando un resultado favorable.","VALORACIÓN / 02")
    explanation=result.get("valuation_explanation",{})
    summary=explanation.get("summary")
    if isinstance(summary,str):b.p(summary,max_h=75)
    else:b.p("El objetivo se obtiene de la capacidad de generar flujos o beneficios residuales y del coste de capital. Una cotización mayor puede reflejar supuestos más exigentes u opcionalidad no modelada; hace falta evidencia para valorarla.")
    b.section("Supuestos que gobiernan la lectura")
    b.table(["Conductor","Valor","Qué debe contrastarse"],[("Ke" if bank else "WACC",pct(capital.get('ke') if bank else capital.get('wacc')),"Misma moneda, estructura de capital y prima de riesgo explícita."),("ERP",pct(a.get('erp')),"Supuesto del analista; no precisión del modelo."),("ROE inicial" if bank else "Margen final",pct(ri.get('roe') if bank else (a.get('ebit_margin') or [None])[-1]),"Persistencia, competencia y capital requerido."),("Payout" if bank else "Crecimiento perpetuo",pct(ri.get('payout') if bank else a.get('g_terminal')),"Sostenibilidad del reparto o de la reinversión terminal.")],widths=[123,75,CONTENT-198])
    b.section("Escenarios operativos")
    if cases:b.bars([k.upper() for k in ('bear','base','bull')],[cases.get(k,{}).get('target_price') for k in ('bear','base','bull')],height=105,unit=currency+" por acción",reference=result.get('price'))
    else:
        b.p("El emisor se valora por Residual Income. FCFF no se activa para una financiera sin un modelo operativo de reinversión y deuda apropiado.")
        projection=ri.get('projection',[])
        b.table(['Expectativa modelada','Referencia capturada'],[('Patrimonio inicial por acción',fmt(ri.get('book_value_per_share'))+' '+currency),('Exceso de rentabilidad inicial',pct(ri.get('roe')-ri.get('ke')) if number(ri.get('roe')) is not None and number(ri.get('ke')) is not None else 'N/D'),('Rentabilidad al final del plan',pct(projection[-1].get('roe')) if projection else 'N/D'),('Restricción de interpretación','CET1 y calidad crediticia deben revisarse por separado.')],widths=[220,CONTENT-220])
    implied=explanation.get('implied_assumptions',{})
    if isinstance(implied,list) and implied:
        b.section("Qué tendría que cambiar para igualar el precio")
        selected=[v for v in implied if v.get('id') in {'discount_rate','terminal_growth'}][:2]
        b.table(['Hipótesis aislada','Resultado','Estado'],[(v.get('label'),pct(v.get('value')) if v.get('unit')=='fraction' else fmt(v.get('value')),'Solución en rango' if v.get('status')=='SOLVED' else 'Sin solución en rango') for v in selected],widths=[CONTENT-210,85,125])
        b.p("Cada solución mantiene los demás inputs. No demuestra que la hipótesis resultante sea defendible ni identifica una previsión única.",small=True,max_h=35)
    # The executive page already states this interpretation limit. Avoid a
    # repeated callout crowding out the model-specific reverse-DCF table.
    # 03 - Business model and cash model.
    b.start("Perfil y modelo de negocio",profile.get('name') or result.get('ticker',''),"EMPRESA / 03")
    b.table(["Sector / industria","País","Empleados"],[[str(profile.get('sector') or 'N/D')+' / '+str(profile.get('industry') or 'N/D'),profile.get('country') or 'N/D',fmt(profile.get('employees'),0)]],widths=[CONTENT-175,65,110])
    description=profile.get('description')
    b.section("Actividad y propuesta económica")
    business=brief['business_model']
    b.p(business['summary'],max_h=105)
    b.p("Lectura estructurada del perfil; no se reproduce la descripción comercial. Fuente completa: "+str(profile.get('source') or 'no disponible')+".",small=True,max_h=42)
    b.table(['Eslabón','Hipótesis económica que debe contrastarse'],business['channels'],widths=[100,CONTENT-100])
    b.section("Cómo se transforma actividad en caja")
    if bank:
        b.cards([('ROE observado',pct(facts['roe']),'Base FY '+str(facts.get('fiscal_period') or 'N/D')),('Rentabilidad exigida',pct(facts['discount_rate']),'Ke del mismo modelo'),('Exceso inicial',pct(facts['roe']-facts['discount_rate']) if number(facts['roe']) is not None and number(facts['discount_rate']) is not None else 'N/D','ROE - Ke; no perpetuo')])
    else:
        b.bars(["Ingresos FY","EBIT FY","CFO FY","Capex FY"],[facts['revenue']/scale if facts['revenue'] is not None else None,value(statements[-1],'ebit')/scale if statements and value(statements[-1],'ebit') is not None else None,facts['cfo']/scale if facts['cfo'] is not None else None,facts['capex']/scale if facts['capex'] is not None else None],height=135,unit="Millones "+currency+". CFO y EBIT no son la misma magnitud.")
    # 04 - Sector and comparable evidence.
    b.start("Sector y posición relativa","La exposición sectorial observada se distingue de las inferencias competitivas.","ENTORNO / 04")
    sector=data.get('research_context',{}).get('sector',{})
    peers=_metric(result,1).get('comparables',[])
    b.p("Clasificación: "+str(profile.get('sector') or 'N/D')+" / "+str(profile.get('industry') or 'N/D')+". Una clasificación del proveedor no acredita cuota de mercado, poder de precios ni ventajas duraderas.")
    if sector.get('status')=='OK':
        b.cards([('Proxy sectorial',sector.get('ticker','N/D'),'ETF EEUU, en USD'),('Retorno 6 meses',pct(sector.get('return_6m')),'Observado, no previsto'),('Retorno 1 año',pct(sector.get('return_1y')),'Fecha '+str(sector.get('date','N/D')))])
        sector_dates,sector_series=_sector_series(data,sector)
        b.line(sector_dates,sector_series,height=170,unit='Cierres ajustados normalizados. Correlación histórica no implica causalidad.')
        b.p(sector.get('scope') or 'Referencia sectorial, no universo de competidores.',small=True,max_h=36)
    elif sector:b.p("Proxy sectorial: "+str(sector.get('ticker','N/D'))+" | Estado: "+str(sector.get('status','N/D'))+". "+str(sector.get('reason','')),small=True,max_h=45)
    if peers:
        b.section("Comparables que superan el filtro")
        b.table(["Empresa","EV/EBITDA","PER forward","P/B"],[(p.get('symbol'),fmt(p.get('ev_ebitda'),1),fmt(p.get('forward_pe'),1),fmt(p.get('price_book'),1)) for p in peers[:3]],widths=[CONTENT-240,80,80,80])
    else:b.p("Comparables: grupo verificado insuficiente. El proxy no es una media de márgenes empresariales ni justifica una prima automática.",small=True,max_h=36)
    b.section("Preguntas para profundizar en la industria")
    sector_rows=[("Demanda y precio","Volumen, precio y mezcla por segmento.","Cambio ingresos FY: "+pct(facts['revenue_growth'])),("Economía unitaria","Retención, costes y retorno de la inversión.","ROE: "+pct(facts['roe']) if bank else "Margen EBIT: "+pct(facts['operating_margin']))]
    if sector.get('status')!='OK':sector_rows.append(("Estructura competitiva","Cuotas, capacidad, regulación y sustitutos.","Sin evidencia sectorial específica en el snapshot"))
    b.table(["Eje","Prueba necesaria","Señal observada"],sector_rows,widths=[105,205,CONTENT-310])
    # 05 - Macro channels without invented forecasts.
    b.start("Macro y transmisión al negocio","Tipos, actividad e inflación son canales de riesgo; su impacto depende del negocio y del balance.","ENTORNO / 05")
    macro=data.get('research_context',{}).get('macro',{});indicators=macro.get('indicators') or data.get('macro',{})
    indicator_rows=[]
    for key,item in list(indicators.items())[:4]:
        if isinstance(item,dict):
            unit={'puntos porcentuales':'pp'}.get(item.get('unit'),item.get('unit',''))
            amount=fmt(item.get('value'))+(' '+str(unit) if number(item.get('value')) is not None else '')
            indicator_rows.append((item.get('name',key),amount,str(item.get('period') or item.get('date') or 'N/D'),'BCE' if 'ecb.europa' in str(item.get('source','')) else 'FRED / fuente primaria' if 'stlouisfed' in str(item.get('source','')) else _short(item.get('source','N/D'),35)))
        elif number(item) is not None:indicator_rows.append((key,fmt(item,3),'Fecha en snapshot','Dato aportado'))
    if indicator_rows:b.table(["Indicador","Dato","Fecha","Origen"],indicator_rows,widths=[135,65,90,CONTENT-290])
    else:b.callout("No constan indicadores macro fechados suficientes. No se fabrica un PMI, una probabilidad de recesión ni una perspectiva del banco central.",GOLD)
    rf=data.get('risk_free_input',{})
    b.p("Referencia libre de riesgo: "+pct(a.get('rf'))+" en "+currency+". Fuente: "+str(rf.get('source') or 'supuesto aportado')+". Fecha: "+str(rf.get('date') or 'N/D')+".",small=True,max_h=48)
    policy=indicators.get('policy_rate',{})
    if isinstance(policy,dict) and policy.get('history'):
        dated=policy['history'][-24:]
        b.line([p.get('date','') for p in dated],[(policy.get('name','Tipo de política'),[p.get('value') for p in dated])],height=140,unit='Porcentaje. '+str(macro.get('region',''))+'; fecha y frecuencia de la serie original.')
    b.section("Mapa de transmisión")
    b.table(["Shock condicionado","Canal","Qué revisar"],[("Tipos más altos","Descuento; financiación y coste de oportunidad.","Sensibilidad de Ke/WACC; vencimientos, coste marginal y capital."),("Menor actividad","Volumen, mezcla y riesgo de crédito.","Ingresos, márgenes, provisiones y elasticidad de demanda."),("Inflación / divisas","Costes, precios e inversión de reposición.","Capacidad de trasladar costes y descalce de moneda.")],widths=[113,180,CONTENT-293])
    b.p("Contexto macro fechado, separado del rating: estos canales no constituyen un predictor calibrado.",small=True,max_h=28)
    # 06 - Financial evolution.
    b.start("Evolución económico-financiera","Resumen de FY comparables. Los estados completos y el linaje quedan en el anexo separado.","FINANZAS / 06")
    b.line(years,[("Ingresos",[value(r,'revenue')/scale if value(r,'revenue') is not None else None for r in statements]),("Beneficio neto" if bank else "EBIT",[value(r,'net_income' if bank else 'ebit')/scale if value(r,'net_income' if bank else 'ebit') is not None else None for r in statements])],height=183,unit="Millones "+currency,zero=True)
    b.section("Márgenes y conversión")
    financial_rows=[]
    for row in statements[-4:]:
        rev=value(row,'revenue');cfo=value(row,'operating_cashflow');cx=value(row,'capex');earn=value(row,'net_income' if bank else 'ebit')
        if bank and value(row,'common_net_income') is not None:earn=value(row,'common_net_income')
        if bank:financial_rows.append((row.get('period'),money(rev),money(earn),money(value(row,'common_equity') if value(row,'common_equity') is not None else value(row,'equity'))))
        else:financial_rows.append((row.get('period'),money(rev),pct(ratio(earn,rev)),money(cfo-cx if cfo is not None and cx is not None else None),pct(ratio(cx,rev))))
    if bank:
        b.table(["FY","Ingresos M","Beneficio común M","Patrimonio común M"],financial_rows,widths=[100,115,130,CONTENT-345])
        b.p("En banca, depósitos, intereses, provisiones y capital forman parte del negocio. CFO-Capex no es una medida suficiente de caja distribuible. El Residual Income utiliza patrimonio y rentabilidad común bajo sus propias convenciones.",max_h=75)
    else:
        b.table(["FY","Ingresos M","Margen EBIT","CFO-Capex M","Capex/ing."],financial_rows,widths=[91,101,101,105,CONTENT-398])
        b.p("CFO-Capex es una observación de caja reportada. No se etiqueta como FCFF: el FCFF de valoración utiliza NOPAT, D&A, Capex y cambio de NWC bajo sus propias convenciones.",max_h=60)
        b.line(years,[("Margen EBIT",[ratio(value(r,'ebit'),value(r,'revenue'))*100 if ratio(value(r,'ebit'),value(r,'revenue')) is not None else None for r in statements]),("Margen CFO",[ratio(value(r,'operating_cashflow'),value(r,'revenue'))*100 if ratio(value(r,'operating_cashflow'),value(r,'revenue')) is not None else None for r in statements])],height=130,unit="Porcentaje de ingresos; misma divisa y periodo FY.")
    from financial_core.company_facts import build_company_facts
    cash_diagnosis=(result.get('financial_facts') or build_company_facts(result)).get('cash_conversion',{})
    cash_labels={'SEVERE':'DETERIORO GRAVE','REVIEW':'REVISAR DETERIORO','NO_RULE_ALERT':'SIN ALERTA DE ESTAS REGLAS','NOT_APPLICABLE':'NO APLICABLE','INSUFFICIENT_DATA':'HISTORIA INSUFICIENTE','NOT_MEANINGFUL_WITH_LOSS_OR_MISSING':'NO INTERPRETABLE CON PÉRDIDAS/DATOS AUSENTES'}
    b.p('Conversión a caja: '+cash_labels.get(cash_diagnosis.get('status'),'SIN DIAGNÓSTICO')+'. CFO/beneficio FY '+fmt(cash_diagnosis.get('latest_conversion'))+'x frente a '+fmt(cash_diagnosis.get('baseline_conversion'))+'x en tres FY previos. Cambio margen CFO: '+pct(cash_diagnosis.get('cfo_margin_change'))+'. La causa del circulante no está demostrada sin conciliación.',small=True,max_h=55)
    # 07 - Cash quality and balance.
    b.start("Calidad de caja y capital","Flujos, balance y rentabilidad se contrastan antes de interpretar el precio objetivo.","FINANZAS / 07")
    if bank:
        b.cards([("ROE inicial",pct(ri.get('roe')),"Base de RI"),("Ke",pct(ri.get('ke')),"Rentabilidad exigida"),("Payout",pct(ri.get('payout')),"Reparto sostenible supuesto")])
    else:b.bars(["CFO FY","Capex FY","CFO - Capex"],[facts['cfo']/scale if facts['cfo'] is not None else None,facts['capex']/scale if facts['capex'] is not None else None,facts['fcf']/scale if facts['fcf'] is not None else None],height=145,unit="Millones "+currency)
    b.section("Balance resumido y definición")
    latest=statements[-1] if statements else {}
    common_equity=value(latest,'common_equity')
    if common_equity is None:common_equity=value(latest,'equity')
    balance_rows=[("Activos",money(value(latest,'assets')),"Stock contable FY; no capitalización."),("Patrimonio común",money(common_equity),"Comprobar minoritarios y clase de acción.")]
    if bank:
        balance_rows += [("ROE FY",pct(facts['roe']),"Beneficio común / patrimonio común medio."),("Capital regulatorio","N/D","No se deduce CET1 ni liquidez del patrimonio agregado.")]
    else:
        balance_rows += [("Deuda bruta",money(data.get('fundamentals',{}).get('debt')),"Revisar inclusión de leases y moneda."),("Caja y líquidos",money(data.get('fundamentals',{}).get('cash_and_liquid_investments')),"No se suma dos veces en el bridge.")]
    b.table(["Partida","M "+currency+" / ratio","Lectura"],balance_rows,widths=[125,100,CONTENT-225])
    diagnostic=result.get('diagnostics') or data.get('diagnostics',{})
    metrics=diagnostic.get('metrics',{})
    b.section("Indicadores de calidad con cobertura")
    if bank:
        b.p("Altman, Beneish y Piotroski industriales no se interpretan como semáforo bancario. La solvencia de la entidad exige capital regulatorio, liquidez, calidad de activos y coste del riesgo.")
        b.table(['Prueba específica','Cobertura del snapshot'],[('CET1 / capital requerido','No acreditado por el balance agregado'),('Mora y cobertura / coste del riesgo','Sin serie verificada para este informe'),('Liquidez / depósitos','Requiere información regulatoria específica')],widths=[205,CONTENT-205])
    else:
        b.p("Altman Z: "+fmt(metrics.get('altman_z'))+" | Beneish M: "+fmt(metrics.get('beneish_m'))+" | Piotroski F: "+fmt(metrics.get('piotroski_f'),0)+". N/D significa no medido, no ausencia de riesgo.")
        b.p("Son filtros con ámbito de aplicación, no pruebas de fraude ni de insolvencia. Para scores entre FY se exige comparabilidad temporal y de divisa.",small=True)
    # 08 - Explicit mathematics.
    b.start("Matemática de la valoración","Las magnitudes siguientes proceden del mismo motor que el Excel. Los supuestos no se confunden con observaciones.","MODELO / 08")
    b.section("Coste de capital")
    b.callout("Beta_u = beta_observada / [1 + (1-T) x (D/E)_observado]\nBeta_objetivo = beta_u x [1 + (1-T) x (D/E)_objetivo]\nKe = Rf + beta_objetivo x ERP\nWACC = E/(D+E) x Ke + D/(D+E) x Kd x (1-T)")
    b.table(["Rf","Beta obj.","ERP","Kd","T","Ke / WACC"],[[pct(a.get('rf')),fmt(capital.get('beta_l',a.get('beta_levered'))),pct(a.get('erp')),pct(a.get('kd')),pct(a.get('tax_rate')),pct(capital.get('ke'))+' / '+pct(capital.get('wacc'))]],widths=[70,65,70,70,65,CONTENT-340])
    if bank:
        b.section("Residual Income y clean surplus")
        b.p("NI_t = ROE_t x BV_(t-1); RI_t = NI_t - Ke x BV_(t-1).\nBV_t = BV_(t-1) + NI_t - dividendos_t.\nValor = BV_0 + suma RI_t/(1+Ke)^t.")
        b.table(["Magnitud por acción","Valor"],[("BV inicial",fmt(ri.get('book_value_per_share'))),("ROE inicial / Ke",pct(ri.get('roe'))+' / '+pct(ri.get('ke'))),("Convergencia","ROE converge a Ke; RI terminal igual a cero.")],widths=[180,CONTENT-180])
    else:
        b.section("FCFF del primer año proyectado")
        flow=lambda key:(base.get(key) or [None])[0]
        impact=lambda key:-flow(key) if number(flow(key)) is not None else None
        b.table(["Componente","Valor / millones "+currency,"Identidad"],[("EBIT (base)",_money(flow('ebit'),scale),"EBIT = ingresos x margen"),("NOPAT",_money(flow('nopat'),scale),"EBIT - max(EBIT,0) x T"),("D&A",_signed_money(flow('depreciation'),scale),"+ D&A"),("Capex",_signed_money(impact('capex'),scale),"- Capex"),("Cambio NWC",_signed_money(impact('delta_nwc'),scale),"- (NWC_t - NWC_(t-1))"),("FCFF",_money(flow('fcff'),scale),"NOPAT + D&A - Capex - cambio NWC")],widths=[105,140,CONTENT-245])
    b.p("Las pérdidas operativas no generan un reembolso fiscal automático. NOL, si existe, se valora con su calendario de uso y no como una suma de caja duplicada.",small=True)
    # 09 - Forecasts.
    b.start("Proyecciones y reinversión","La proyección usa supuestos y/o consenso fechado; no representa resultados ya realizados.","MODELO / 09")
    if bank:
        projection=ri.get('projection',[]);labels=[str(p.get('year')) for p in projection]
        b.line(labels,[("BV por acción",[p.get('book_end') for p in projection]),("NI por acción",[p.get('net_income') for p in projection])],height=180,unit=currency+" por acción",zero=True)
        indices=list(range(len(projection))) if len(projection)<=8 else [0,1,2,len(projection)//2,len(projection)-3,len(projection)-2,len(projection)-1]
        b.table(["Año","BV inicial","ROE","Dividendo","RI","PV RI"],[(projection[i]['year'],fmt(projection[i].get('book_start')),pct(projection[i].get('roe')),fmt(projection[i].get('dividends')),fmt(projection[i].get('residual_income')),fmt(projection[i].get('pv_residual_income'))) for i in indices],widths=[40,92,70,92,92,CONTENT-386])
    else:
        n=len(base.get('fcff',[]));labels=[str(i+1) for i in range(n)]
        b.line(labels,[("Ingresos",[v/scale for v in base.get('revenue',[])]),("FCFF",[v/scale for v in base.get('fcff',[])])],height=176,unit="Millones "+currency,zero=True)
        indices=list(range(n)) if n<=8 else [0,1,2,n//2,n-3,n-2,n-1]
        b.table(["Año","Ingresos M","Margen EBIT","FCFF M","PV FCFF M"],[(i+1,_money(base['revenue'][i],scale),pct(ratio(base['ebit'][i],base['revenue'][i])),_money(base['fcff'][i],scale),_money(base['pv_fcff'][i],scale)) for i in indices],widths=[40,110,110,115,CONTENT-375])
    b.p("El calendario presupuestario se declara en el snapshot. Sin datos trimestrales o calendarios de caja no se inventan flujos parciales ni se afirma una precisión intradía del DCF.",small=True,max_h=48)
    # 10 - Terminal and bridge.
    b.start("Terminal, descuento y puente","No se promedian dos terminales incompatibles ni se suman partidas dos veces.","MODELO / 10")
    if bank:
        b.callout("RI separa el patrimonio inicial del valor presente del exceso de rentabilidad. Para este emisor no se aplica un bridge industrial EV-deuda-caja.")
        rows=ri.get('projection',[])
        b.bars(["Book value inicial","PV beneficios residuales","Valor RI"],[ri.get('book_value_per_share'),sum(p.get('pv_residual_income',0) for p in rows),ri.get('target_price')],height=175,unit=currency+" por acción")
        ddm=l2.get('ddm',{})
        b.table(["Contraste","Resultado"],[("DDM multietapa",fmt(ddm.get('target_price'))),("Crecimiento dividendo / g",pct(ddm.get('stage1_growth'))+' / '+pct(ddm.get('terminal_growth'))),("Límite","DPS y payout deben ser compatibles con capital y beneficios.")],widths=[170,CONTENT-170])
    else:
        terminal_formula=l2.get('terminal_policy',{}).get('formula')
        note=('\nFCFF_(n+1) = '+terminal_formula) if terminal_formula else '\nSnapshot sin política terminal detallada: se conserva el terminal capturado, sin revalorarlo al exportar.'
        b.p("TV = FCFF_(n+1)/(WACC-g), con WACC > g. El flujo terminal sigue la normalización de reinversión declarada por el modelo."+note+"\nEV = suma PV(FCFF_t) + PV(TV). Equity = EV + caja + activos no operativos + asociadas + PV NOL - deuda - leases - pensiones - minoritarios.")
        bridge=l2.get('bridge',{})
        cash_adjustment=sum(bridge.get(k,0) for k in ('cash','non_operating_assets','associates'))
        debt_adjustment=sum(bridge.get(k,0) for k in ('debt','leases','pension','minorities'))
        bridge_rows=[('EV',money(bridge.get('ev'))+' M '+currency),('Caja + activos no operativos + asociadas',money(cash_adjustment)+' M '+currency),('Deuda + leases + pensiones + minoritarios',money(debt_adjustment)+' M '+currency),('PV NOL',money(bridge.get('nol_pv'))+' M '+currency),('Equity',money(bridge.get('equity'))+' M '+currency),('Acciones diluidas',money(base.get('diluted_shares'))+' M acciones'),('Precio/acción Gordon / salida múltiplo',fmt(base.get('target_price'))+' / '+fmt(base.get('exit_target_price'))+' '+currency)]
        terminal_fcff=base.get('terminal_fcff')
        if number(terminal_fcff) is None and number(base.get('terminal_value')) is not None and number(l2.get('wacc')) is not None and number(l2.get('g_terminal')) is not None:
            terminal_fcff=base['terminal_value']*(l2['wacc']-l2['g_terminal'])
        if number(terminal_fcff) is not None:bridge_rows.insert(0,('FCFF terminal n+1',money(terminal_fcff)+' M '+currency))
        b.table(["Puente","Valor / unidad"],bridge_rows,widths=[300,CONTENT-300])
        b.section("Sensibilidad WACC / g: precio por acción")
        b.heatmap(l2.get('sensitivity',{}))
    if bank:b.p("RI depende del patrimonio común, el exceso ROE-Ke y su persistencia. Aquí el exceso converge a cero; no se perpetúa una ventaja sin evidencia. Un DDM requiere dividendos y crecimiento compatibles con Ke y con el capital distribuible.",small=True,max_h=60)
    else:b.p("El múltiplo de salida requiere una hipótesis explícita del analista. N/D es falta de supuesto o combinación inválida, no un terminal de cero.",small=True,max_h=42)
    # 11 - Uncertainty and scenarios.
    b.start("Riesgo, Monte Carlo y escenarios","La distribución del valor DCF y el riesgo histórico del precio responden a preguntas distintas.","RIESGO / 11")
    quant=result.get('quant',{})
    if not quant and len(data.get('price_history',[]))>=61:
        from financial_core.market_statistics import market_statistics
        try:quant=market_statistics(data['price_history'],rf=a.get('rf',.03),spot=result.get('price'),paths=100,horizon=21,seed=result.get('reproducibility',{}).get('seed',42))
        except ValueError:quant={}
    if bank:
        from layers.layer_2_fundamental import residual_income
        rates=np.linspace(max(.001,ri.get('ke',.05)-.02),ri.get('ke',.05)+.02,21)
        curves=[]
        for shock,label in [(-.02,'ROE -2 pp'),(0.,'ROE base'),(.02,'ROE +2 pp')]:
            curves.append((label,[residual_income(ri['book_value_per_share'],ri['roe']+shock,ri['payout'],float(rate),len(ri['projection']))['target_price'] for rate in rates]))
        b.line([pct(v) for v in rates],curves,height=210,unit='Ke en el eje horizontal; valor RI por acción. Shocks sin probabilidad asignada.')
        b.cards([('Volatilidad histórica',pct(quant.get('metrics',{}).get('annualized_volatility')),'Retornos diarios observados'),('Máx. drawdown',pct(quant.get('metrics',{}).get('max_drawdown')),'Cierres diarios; no intradía'),('VaR 95% diario',pct(quant.get('tail_risk',{}).get('0.95',{}).get('var')),'Pérdida empírica de posición larga')])
        b.section('Cómo interpretar la sensibilidad bancaria')
        b.p('Se recalcula el mismo Residual Income cambiando Ke y ROE inicial, con book value, payout y horizonte constantes. No se genera un Monte Carlo industrial ficticio para el banco ni se confunde el escenario con una probabilidad de ganar.')
        b.callout('La sensibilidad no captura por sí sola provisiones extraordinarias, restricciones regulatorias, calidad crediticia o riesgos de liquidez. Requieren evidencia específica de la entidad.',GOLD)
    else:
        b.histogram(mc.get('price_samples',[]),result.get('price'))
        qs=mc.get('percentiles',{})
        b.cards([('P05 / mediana',fmt(qs.get('p05'))+' / '+fmt(qs.get('p50')),'Valor DCF condicionado'),('P95',fmt(qs.get('p95')),currency+' por acción'),('Simulaciones',fmt(mc.get('computed_draws'),0),status_label(mc.get('sampling_distribution','No ejecutado')))])
        checkpoints=mc.get('numerical_checkpoints',[])
        last=checkpoints[-1] if checkpoints else {}
        b.table(["Control numérico","Resultado"],[('Aceptados / rechazados',str(last.get('accepted','N/D'))+' / '+str(last.get('rejected','N/D'))),('Error estándar relativo de la media',pct(last.get('relative_mean_se'),2)),('Convergencia de muestreo',status_label(last.get('converged','N/D'))),('Riesgo entre cierres: vol / drawdown',pct(quant.get('metrics',{}).get('annualized_volatility'))+' / '+pct(quant.get('metrics',{}).get('max_drawdown')))],widths=[270,CONTENT-270])
        b.p("La muestra dibujada puede ser un subconjunto exportado; el gráfico muestra el rango P01-P99 de esa muestra. Los cuantiles y controles usan los aceptados del cálculo original. La fracción de valores bajo mercado no es probabilidad de caída de la acción.",small=True,max_h=65)
        b.callout("Más draws reducen el ruido de muestreo, no el error de hipótesis. Una simulación sin calibración predictiva no garantiza precisión del 2%.",GOLD)
    # 12 - SWOT.
    b.start("DAFO financiero y sus límites","Inferencias financieras, no investigación comercial completa. Los IDs remiten al anexo de evidencia.","ESTRATEGIA / 12")
    positions=[('FORTALEZAS','strengths',TEAL),('DEBILIDADES','weaknesses',RED),('OPORTUNIDADES','opportunities',BLUE),('AMENAZAS','threats',GOLD)]
    top=b.y;gap=14;cw=(CONTENT-gap)/2;ch=235
    for index,(title,key,tone) in enumerate(positions):
        x=LEFT+(index%2)*(cw+gap);y=top-(index//2)*(ch+gap);c=b.canvas
        c.setFillColor(PALE);c.roundRect(x,y-ch,cw,ch,5,fill=1,stroke=0);c.setFillColor(tone);c.rect(x,y-4,cw,4,fill=1,stroke=0)
        c.setFont('FA-Bold',11);c.drawString(x+12,y-25,title)
        yy=y-43
        for item in brief['swot'][key][:1]:
            yy=b.paragraph(escape(item['text']),x+12,yy,cw-24,max_h=153,raw=True)-10
            yy=b.paragraph(item['kind']+' | '+', '.join(item['evidence']),x+12,yy,cw-24,small=True,max_h=36)-12
    b.y=top-2*ch-gap-13
    b.p(brief['qualification'],small=True,max_h=58)
    b.p('Se prioriza una conclusión por cuadrante. Las inferencias adicionales y sus referencias constan en el anexo separado.',small=True,max_h=32)
    # 13 - CAME.
    b.start("Plan de contraste: CAME","Acciones de investigación y condiciones de seguimiento; no órdenes de inversión.","ESTRATEGIA / 13")
    for item in brief['came']:
        b.section(item['action']+' - '+item['objective'])
        b.p(item['condition'],max_h=58)
        b.p('Métrica: '+item['metric']+' | Evidencia: '+', '.join(item['evidence']),small=True,max_h=26)
    b.callout("Antes de capitalizar una oportunidad, exigir evidencia del negocio, inversión necesaria, riesgo y fecha de realización. La matriz no convierte una posibilidad en ingresos seguros.")
    # 14 - Conclusion, analyst review and source map.
    b.start("Conclusiones y fuentes","Síntesis condicionada al conjunto de datos; el anexo conserva el detalle verificable.","CIERRE / 14")
    b.callout('Valor del modelo: '+fmt(final.get('target_price'))+' '+currency+' | Referencia: '+fmt(result.get('price'))+' '+currency+' | Brecha: '+pct(final.get('upside'))+'. No se modifica la conclusión para evitar resultados negativos.')
    review=result.get('analyst_review',{})
    b.section("Interpretación y evidencia pendiente")
    if review.get('status')=='GENERATED_UNVERIFIED' and review.get('sections'):
        for section in review['sections'][:2]:
            b.p(str(section.get('title','Revisión local'))+': '+str(section.get('reasoning_summary','')),max_h=66)
        b.p('Opinión generativa local no certificada; modelo '+str(review.get('model','N/D'))+'. Revisar citas y semántica antes de usarla.',small=True,max_h=40)
    else:b.p("La interpretación es una síntesis por reglas sobre el snapshot. No se adjunta una opinión generativa revisada. La tesis requiere contrastar los factores de negocio que no figuran en el conjunto capturado.",max_h=60)
    b.section("Qué falta para una investigación completa")
    pending=[(c['label'], 'Parcial' if c['status']=='PARTIAL' else 'Pendiente') for c in readiness['criteria'] if c['status']!='AVAILABLE']
    b.table(['Bloque de evidencia','Cobertura'],pending[:4] or [('Criterios documentados','Revisar vigencia y calidad')],widths=[CONTENT-95,95])
    if len(pending)>4:b.p('Otros bloques pendientes: '+', '.join(label for label,_ in pending[4:])+'. Criterios y siguientes pasos completos en el anexo.',small=True,max_h=40)
    b.section("Mapa de fuentes y reproducción")
    sources=result.get('sources') or data.get('sources',[])
    source_rows=[]
    for source in sources:
        label=source_label(source.get('id','SOURCE'))
        address=source.get('source') or source.get('url') or source.get('reason') or 'Input del snapshot'
        row=(label,status_label(source.get('status','N/D')),_short(address,88))
        if row not in source_rows:source_rows.append(row)
    b.table(['Origen','Estado','Referencia'],source_rows[:3] or [('Snapshot','Aportado','Datos y supuestos del análisis')],widths=[115,90,CONTENT-205])
    repro=result.get('reproducibility',{})
    b.p('Snapshot SHA-256: '+str(repro.get('snapshot_sha256','N/D'))[:24]+'...\nCódigo: '+str(repro.get('code_sha256','N/D'))[:24]+'... | Semilla: '+str(repro.get('seed','N/D')),small=True,max_h=38)
    b.p('Los estados completos, IDs de evidencia, controles y linaje por campo se descargan en el anexo financiero separado. Excel permite revisar las fórmulas; JSON conserva la reproducción completa.',small=True,max_h=50)
    return b.finish()


def build_financial_appendix(result):
    """Raw states, field evidence and all validation rows outside the main body."""
    _fonts();out=BytesIO();data=result.get('data') or result.get('snapshot',{}).get('data',{})
    body=ParagraphStyle('Appendix',fontName='FA-Regular',fontSize=10,leading=13,spaceAfter=7,textColor=INK)
    heading=ParagraphStyle('AppendixHeading',fontName='FA-Bold',fontSize=19,leading=24,spaceAfter=15,textColor=INK)
    small=ParagraphStyle('AppendixSmall',fontName='FA-Regular',fontSize=9,leading=12,textColor=INK)
    p=lambda text,style=body:Paragraph(escape(_text(text)),style)
    def table(headers,rows,widths):
        cells=[[Paragraph('<b>'+escape(_text(v))+'</b>',small) for v in headers]]
        cells.extend([p(v,small) for v in row] for row in rows)
        t=Table(cells,colWidths=widths,repeatRows=1,hAlign='LEFT')
        t.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),PALE),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),6),('BOTTOMPADDING',(0,0),(-1,-1),6),('LINEBELOW',(0,0),(-1,-1),.3,LINE)]))
        return t
    brief=build_research_brief(result)
    story=[p('Anexo financiero y de evidencia',heading),p(str(result.get('ticker',''))+' | '+str(result.get('generated_at',''))),
        p('Separado de la síntesis principal. Cuentas en importes originales del proveedor; no se rellenan ausencias con ceros. El contenido no se refresca al exportar.'),
        table(['ID','Magnitud / interpretación','Dato / unidad','Periodo'],[(k,v['label'],(pct(v['value'],2) if v['unit']=='fraction' else fmt(v['value'],2)+' '+str(v['unit'])),v.get('period') or 'Snapshot') for k,v in brief['evidence'].items()],[40,205,130,CONTENT-375]),PageBreak(),p('Cobertura editorial y límites',heading),p(brief['readiness']['summary']),p(brief['readiness']['definition']),table(['Criterio','Cobertura','Evidencia / siguiente paso'],[(c['label'],{'AVAILABLE':'Documentado','PARTIAL':'Parcial','MISSING':'Pendiente'}[c['status']],c['detail']) for c in brief['readiness']['criteria']],[125,85,CONTENT-210]),PageBreak(),p('Estados anuales seleccionados',heading)]
    for annual in sorted(data.get('statements',[]),key=lambda r:r.get('period',''),reverse=True):
        story.extend([p('FY '+str(annual.get('period'))+' | '+str(annual.get('currency'))),table(['Métrica','Valor original','Unidad / código'],[(key,fmt(item.get('value'),3),str(item.get('unit',''))+' / '+str(item.get('raw_code',''))) for key,item in annual.get('values',{}).items() if isinstance(item,dict)],[170,140,CONTENT-310]),Spacer(1,16)])
    story.extend([PageBreak(),p('DAFO financiero ampliado',heading),p(brief['qualification']),table(['Bloque','Inferencia condicionada','Evidencia'],[(label,item['text'],', '.join(item['evidence'])) for label,key in [('Fortalezas','strengths'),('Debilidades','weaknesses'),('Oportunidades','opportunities'),('Amenazas','threats')] for item in brief['swot'][key]],[90,CONTENT-160,70]),PageBreak(),p('Controles y nodos completos',heading),table(['Comprobación','Estado','Detalle'],[(c.get('check'),c.get('status'),c.get('detail')) for c in result.get('checkpoints',[])],[150,70,CONTENT-220]),Spacer(1,14),table(['Nodo','Estado','Mensaje'],[(n.get('node'),n.get('status'),n.get('message')) for n in result.get('nodes',[])],[55,70,CONTENT-125]),PageBreak(),p('Fuentes y linaje',heading)])
    profile=_profile(data)
    if profile.get('source'):story.extend([p('Perfil corporativo: consultar la descripción completa en '+str(profile['source'])),Spacer(1,12)])
    for source in result.get('sources') or data.get('sources',[]):
        story.append(p(str(source.get('id','SOURCE'))+' | '+str(source.get('status',''))+' | '+str(source.get('source') or source.get('url') or source.get('reason') or 'Input capturado')))
    comparisons=result.get('source_comparisons') or data.get('source_comparisons',[])
    if comparisons:story.extend([Spacer(1,14),p('Contrastes entre fuentes'),table(['Métrica / periodo','Estado','Diferencia relativa'],[(str(r.get('metric'))+' '+str(r.get('period')),r.get('status'),pct(r.get('relative_gap'),4)) for r in comparisons],[290,80,CONTENT-370])])
    repro=result.get('reproducibility',{})
    story.extend([Spacer(1,14),p('Snapshot SHA-256: '+str(repro.get('snapshot_sha256','N/D'))),p('Código SHA-256: '+str(repro.get('code_sha256','N/D')))])
    def footer(canvas,doc):
        canvas.setFont('FA-Regular',8);canvas.setFillColor(MUTED);canvas.drawString(LEFT,28,'Finding Alphas | Anexo | '+result.get('ticker',''));canvas.drawRightString(WIDTH-LEFT,28,str(doc.page))
    doc=SimpleDocTemplate(out,pagesize=A4,leftMargin=LEFT,rightMargin=LEFT,topMargin=48,bottomMargin=48,title='Anexo financiero '+result.get('ticker',''))
    doc.build(story,onFirstPage=footer,onLaterPages=footer)
    return out.getvalue()
