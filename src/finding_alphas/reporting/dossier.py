from base64 import b64decode
from datetime import date, datetime
from html import escape
from io import BytesIO
from math import ceil, isfinite

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from finding_alphas.portfolio.policy import evaluate
from finding_alphas.research.valuation import invested, nopat
from finding_alphas.research.context import information_audit, research_scope
from finding_alphas.research.financial_hub import STATUS_LABELS
from finding_alphas.research.math_approval import review_snapshot
from .fonts import paragraph_markup


NAVY = colors.HexColor("#172A43")
INK = colors.HexColor("#243650")
MUTED = colors.HexColor("#50617A")
TEAL = colors.HexColor("#127367")
PALE = colors.HexColor("#E8F3F3")
BORDER = colors.HexColor("#D7E0EA")
PAGES = (
    "Tesis de inversión", "Guía de lectura", "Empresa y actividad", "CEO, dirección y gobierno",
    "Economía del negocio", "Sector y referencia de mercado", "Matriz de cobertura",
    "Resultados anuales", "Balance", "Flujo de caja", "Deuda y liquidez", "ROIC y ROIIC",
    "Múltiplos y precio", "Supuestos de valoración", "Proyecciones", "Puente y sensibilidad",
    "Monte Carlo", "Comportamiento bursátil", "Riesgo histórico", "Matriz de riesgo",
    "Indicios", "Juicio cualitativo", "Gestor simulado", "Fuentes y documentos", "Reproducción y controles",
)
ANNUAL_FIELDS = {
    "revenue":"Ingresos","ebit":"Resultado operativo","net_income":"Beneficio","cfo":"Caja operativa",
    "capex":"Capex","depreciation":"Depreciación","assets":"Activos","liabilities":"Pasivos",
    "equity":"Patrimonio consolidado","common_equity":"Patrimonio común","cash":"Efectivo","debt":"Deuda",
    "current_assets":"Activo corriente","current_liabilities":"Pasivo corriente",
}
STRATEGY_LABELS = {"VALUE":"Value", "SMALL_MID":"Small / mid cap", "LARGE_DIP":"Grande con caída"}
MISSING_DATA = "[DATO NO DISPONIBLE EN EL DOCUMENTO]"


def fmt(value, decimals=2):
    if not isinstance(value,(int,float)) or not isfinite(value):
        return "N/D"
    return f"{value:,.{decimals}f}".translate(str.maketrans(",.",".,"))


def pct(value):
    return fmt(value*100,1)+" %" if isinstance(value,(int,float)) and isfinite(value) else "N/D"


def pp(value):
    return fmt(value * 100, 1) + " pp" if isinstance(value, (int, float)) and isfinite(value) else "N/D"


def million(value):
    return fmt(value/1_000_000,1) if isinstance(value,(int,float)) else "N/D"


class Book:
    def __init__(self,snapshot):
        self.file = BytesIO()
        self.canvas = Canvas(self.file,pagesize=A4,pageCompression=1)
        self.canvas.setTitle(f"{snapshot['symbol']} | Dossier de investigación")
        self.canvas.setAuthor("Finding Alphas")
        self.width,self.height = A4
        self.symbol = snapshot["symbol"]
        self.issuer_only = bool(snapshot.get("issuer"))
        self.stamp = snapshot["as_of"][:10]
        self.page_number = 0
        self.section_number = 0
        self.left = 45
        self.inner = self.width-90

    def page(self,section,kicker,*,title=None,continuation=False):
        if self.page_number:
            self.canvas.showPage()
        self.page_number += 1
        if not continuation:
            self.section_number += 1
        self.section = section
        self.title = title or PAGES[self.section_number-1]
        if not continuation:
            key = f"section-{self.section_number}"
            self.canvas.bookmarkPage(key)
            self.canvas.addOutlineEntry(self.title,key,level=0)
        c = self.canvas
        c.setFillColor(NAVY)
        c.rect(0,self.height-106,self.width,106,fill=1,stroke=0)
        c.setFillColor(colors.HexColor("#8EE3CE"))
        c.setFont("Helvetica-Bold",10)
        c.drawString(self.left,self.height-34,"FINDING ALPHAS   /   INVESTIGACIÓN")
        c.setFillColor(colors.white)
        title = "Ficha de entidad legal" if self.issuer_only and self.page_number == 1 else self.title
        size = min(24, 24*self.inner/max(c.stringWidth(title,"Helvetica-Bold",24),1))
        c.setFont("Helvetica-Bold",size)
        c.drawString(self.left,self.height-73,title)
        c.setFont("Helvetica",10)
        c.drawRightString(self.width-self.left,self.height-34,self.symbol+"   "+self.stamp)
        c.setStrokeColor(BORDER)
        c.line(self.left,43,self.width-self.left,43)
        c.setFillColor(MUTED)
        c.drawString(self.left,28,section.upper()+"   /   DOSSIER")
        c.drawRightString(self.width-self.left-19,28,f"{self.page_number:02d}  /")
        c.saveState()
        c.translate(self.width-self.left-14,28)
        c.doForm("page_total")
        c.restoreState()
        self.y = self.height-124
        self.text(kicker,lead=True)

    def continuation(self):
        self.page(self.section,"Continuación de la sección.",title=self.title,continuation=True)

    def text(self,value,*,lead=False,small=False):
        size = 12 if lead else 9 if small else 10.5
        style = ParagraphStyle("plain",fontName="Helvetica",fontSize=size,leading=size*1.43,
                               textColor=TEAL if lead else INK,splitLongWords=True)
        p = Paragraph(paragraph_markup(str(value)),style)
        pending = [p]
        while pending:
            p = pending.pop(0)
            _,h = p.wrap(self.inner,680)
            if self.y-h < 52:
                parts = p.split(self.inner,max(0,self.y-58))
                if not parts:
                    self.continuation()
                    pending.insert(0,p)
                    continue
                p = parts[0]
                pending = parts[1:]+pending
                _,h = p.wrap(self.inner,680)
            p.drawOn(self.canvas,self.left,self.y-h)
            self.y -= h+(14 if lead else 10)
            if pending:
                self.continuation()

    def headline(self,title):
        if self.y<170:
            self.continuation()
        self.text(title,lead=True)

    def table(self,headers,rows,weights=None):
        headings = ParagraphStyle("heading",fontName="Helvetica-Bold",fontSize=9,leading=12,textColor=colors.white)
        body = ParagraphStyle("body",fontName="Helvetica",fontSize=9,leading=12,textColor=INK,splitLongWords=True)
        def wrap(value,style):
            text = str(value if value not in (None,"") else "N/D")
            if text.startswith("https://") and not any(char.isspace() for char in text):
                link = escape(text,quote=True)
                return Paragraph(f'<link href="{link}" color="#127367">{link}</link>',style)
            return Paragraph(paragraph_markup(text),style)
        weights = weights or [1]*len(headers)
        table = Table([[wrap(x,headings) for x in headers]]+[[wrap(x,body) for x in row] for row in rows],
                      colWidths=[self.inner*weight/sum(weights) for weight in weights],hAlign="LEFT",repeatRows=1,splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0),NAVY),("ROWBACKGROUNDS",(0,1),(-1,-1),[colors.white,PALE]),
            ("LINEBELOW",(0,-1),(-1,-1),.7,BORDER),("VALIGN",(0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",(0,0),(-1,-1),8),("RIGHTPADDING",(0,0),(-1,-1),8),
            ("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5),
        ]))
        pending = [table]
        while pending:
            table = pending.pop(0)
            _,height = table.wrap(self.inner,680)
            if self.y-height<52:
                parts = table.split(self.inner,max(0,self.y-68))
                if not parts:
                    if self.y>self.height-180:
                        raise ValueError("Fila indivisible demasiado alta para el PDF.")
                    self.continuation()
                    pending.insert(0,table)
                    continue
                table = parts[0]
                pending = parts[1:]+pending
                _,height = table.wrap(self.inner,680)
            table.drawOn(self.canvas,self.left,self.y-height)
            self.y -= height+16
            if pending:
                self.continuation()

    def plot(self, points, label, *, as_pct=False, bars=False):
        points = [(str(name),float(value)) for name,value in points if isinstance(value,(int,float)) and isfinite(value)]
        if len(points)<2:
            self.text("Serie insuficiente para dibujar "+label.lower()+".")
            return
        c = self.canvas
        height = 142
        top, bottom = self.y-12, self.y-height
        left, right = self.left+57, self.width-self.left-4
        low, high = min(v for _,v in points),max(v for _,v in points)
        if bars:
            low, high = 0, max(4, 4*ceil(high/4))
        if low==high:
            low,high = low-1,high+1
        y = lambda v: bottom+14+(v-low)/(high-low)*(height-39)
        if bars:
            positions = [(i + .5) / len(points) for i in range(len(points))]
        else:
            try:
                coordinates = [date.fromisoformat(name).toordinal() for name, _ in points]
            except ValueError:
                try:
                    coordinates = [float(name) for name, _ in points]
                except ValueError:
                    coordinates = list(range(len(points)))
            span = coordinates[-1] - coordinates[0]
            positions = ([(point - coordinates[0]) / span for point in coordinates] if span > 0
                         else [i / (len(points) - 1) for i in range(len(points))])
        x = lambda i: left + positions[i] * (right - left)
        if bottom < 54:
            self.continuation()
            return self.plot(points,label,as_pct=as_pct,bars=bars)
        c.setFont("Helvetica",8)
        for i in range(5):
            value = low+(high-low)*i/4
            line = y(value)
            c.setStrokeColor(BORDER)
            c.line(left,line,right,line)
            c.setFillColor(MUTED)
            c.drawRightString(left-6,line-3,pct(value) if as_pct else fmt(value,0 if bars else 1))
        if bars:
            width = (right - left) / len(points) - 1
            c.setFillColor(TEAL)
            for i, (_, value) in enumerate(points):
                c.rect(x(i) - width / 2, y(0), width, y(value) - y(0), fill=1, stroke=0)
        else:
            p = c.beginPath()
            p.moveTo(x(0), y(points[0][1]))
            for i, (_, value) in enumerate(points[1:], 1):
                p.lineTo(x(i), y(value))
            c.setStrokeColor(TEAL)
            c.setLineWidth(1.55)
            c.drawPath(p)
            c.setLineWidth(1)
        for i in sorted({0,len(points)//2,len(points)-1}):
            c.setFillColor(MUTED)
            c.drawCentredString(min(right-20,max(left+17,x(i))),bottom-1,points[i][0][:12])
        self.y = bottom-12
        self.text(label,small=True)

    def finish(self):
        self.canvas.showPage()
        self.canvas.beginForm("page_total")
        self.canvas.setFont("Helvetica",10)
        self.canvas.setFillColor(MUTED)
        self.canvas.drawString(0,0,str(self.page_number))
        self.canvas.endForm()
        self.canvas.save()
        return self.file.getvalue()

    def image(self, data, width, height):
        scale = min(self.inner / width, 310 / height)
        width, height = width * scale, height * scale
        if self.y - height < 55:
            self.continuation()
        self.y -= height
        self.canvas.drawImage(ImageReader(BytesIO(data)), self.left, self.y, width, height, mask="auto")
        self.y -= 12


def annual_table(book,annual,keys,units):
    rows = [[y["period_end"]]+[million(y["values"].get(k)) for k in keys] for y in annual[:8]]
    book.table(["Cierre"]+[ANNUAL_FIELDS[k] for k in keys],rows or [["N/D"]*(len(keys)+1)])
    book.text("Importes en millones de "+units+". Las observaciones originales conservan sus unidades y fechas.",small=True)


def _reasons(rows):
    return ", ".join(row["code"].replace("_"," ").lower() for row in rows[:5]) or "Controles superados"


def dossier(snapshot,filters):
    book = Book(snapshot)
    scope = snapshot.get("research_scope") or research_scope(snapshot.get("company") or {},snapshot.get("sector"),issuer_only=bool(snapshot.get("issuer")))
    if scope["asset_type"] not in {"EQUITY", "PRIVATE"}:
        return asset_dossier(book,snapshot,scope)
    profile = snapshot.get("company") or {}
    filings = snapshot.get("filings") or []
    periods = snapshot.get("annual") or []
    current = periods[0] if periods else {"values":{},"observations":{},"balance":"MISSING","disagreements":[]}
    q = snapshot.get("quote") or {}
    issuer = snapshot.get("issuer") or {}
    v = snapshot["valuation"]
    m = snapshot["metrics"]
    ctl = snapshot["controls"]
    risk = snapshot["risks"]
    signals = snapshot.get("signals") or {}
    reference = snapshot.get("benchmark") or {}
    model = v.get("assumptions",{})
    report_clock = datetime.fromisoformat(snapshot["as_of"])
    decision = evaluate(snapshot,filters,clock=lambda:report_clock)
    math_review = review_snapshot(snapshot)
    if snapshot.get("version") in {"research-3.4-hub","research-3.4.1-hub","research-3.5-hub","research-3.6-hub"}:
        from .committee_report import analytical_pages
        from .hub_appendix import append_calculations
        analytical_pages(book,snapshot,math_review)
        return append_calculations(book,snapshot,math_review,decision)
    cur = snapshot.get("reporting_currency") or "N/D"
    market_label = q.get("currency") or (snapshot.get("market_series") or {}).get("currency") or "N/D"
    name = snapshot["name"]
    market_price = float(q["price"]) if q.get("price") is not None else None
    market_value = fmt(market_price)+" "+market_label if market_price is not None else MISSING_DATA
    quote_timestamp = datetime.fromisoformat(q["observed_at"]).isoformat(timespec="seconds") if q.get("observed_at") else None
    model_price = fmt(v["price"])+" "+cur if v.get("price") is not None else MISSING_DATA

    book.page("Tesis",name+" | "+snapshot["symbol"])
    book.table(["Indicador","Resultado","Base"],[
        ["Último precio observado",market_value,quote_timestamp],
        ["Precio de modelo",model_price,v.get("method") or "Valoración parcial"],
        ["Potencial",pct(v.get("upside")),"Escenario base"],
        ["Margen de seguridad",pct(m.get("margin_of_safety")),"(Valor intrínseco - precio) / valor intrínseco"],
        ["Capitalización",million(m.get("market_cap_eur"))+" M EUR","Acciones actuales y FX"],
        ["Riesgo anualizado",pct(risk.get("annualized_volatility")),"Cierres ajustados; base 252 sesiones"],
    ],[1.2,1,1.6])
    if v.get("reason"):
        book.text(v["reason"])
    if issuer:
        book.text("La sección de emisor identifica el registro legal. Fuentes y documentos enlaza la identificación.")
    else:
        book.text("Estado del gestor: "+(STRATEGY_LABELS[decision["strategy"]]+" supera filtros de análisis"
                  if decision["eligible"] else "pendiente de superar "+_reasons(decision["reasons"]))+".")
        book.plot([(row["date"],row["close"]) for row in snapshot.get("sparkline",[])],
                  f"Precio de cierre histórico, {market_label}")
        book.text("Comparar la fecha de cotización con la del análisis y revisar la sensibilidad antes de interpretar el valor central.")

    book.page("Lectura","Mapa del informe y definición de las principales referencias.")
    book.table(["Bloque","Contenido; navegación mediante marcadores del PDF"],[
        ["Apertura","Identidad y guía" if issuer else "Tesis y guía"],["Empresa","Emisor, dirección, actividad, sector y cobertura"],
        ["Contabilidad","Estados financieros, deuda, caja, retorno y múltiplos"],
        ["Valoración","Supuestos, proyección, sensibilidad y Monte Carlo"],
        ["Mercado","Precio, riesgo histórico y matrices comparativas"],
        ["Decisión","Indicios, juicio cualitativo y políticas del gestor"],
        ["Auditoría","Fuentes, trazabilidad y reproducción"],
        ["Especialización","Sector, mapa de evidencia e integridad; farmacología y ensayos cuando corresponde"],
    ],[1,3])
    book.text("N/D indica un dato ausente, insuficiente o fuera del dominio de la fórmula. El perfil del emisor, la cotización y los estados tienen fechas propias.")
    book.text("Las etiquetas de tesis combinan observaciones cuantitativas con preguntas de revisión. El informe conserva estas preguntas como pendientes de evidencia externa.")
    book.headline("Tres comprobaciones antes de decidir")
    book.table(["Comprobación","Dónde"],[
        ["La cotización corresponde a la bolsa y moneda elegidas", "Emisor y múltiplos"],
        ["Las cuentas tienen continuidad y la valoración resiste cambios", "Cobertura y sensibilidad"],
        ["La tesis explica qué hecho la invalidaría", "Indicios y juicio cualitativo"],
    ],[2.8,1.3])

    book.page("Emisor","Identidad del instrumento y actividad declarada.")
    book.table(["Campo","Observación"],[
        ["Emisor",name],["Símbolo",snapshot["symbol"]],["Mercado",snapshot.get("exchange")],
        ["País del perfil",profile.get("country")],["Domicilio legal" if issuer else "Mercado indexado",snapshot.get("country")],
        ["Sector",profile.get("sector") or snapshot.get("sector")],["Industria",profile.get("industry")],
        ["Empleados reportados",fmt(profile.get("employees"),0)],["ISIN",snapshot.get("isin")],
        ["CIK SEC",snapshot.get("cik")],["Web corporativa",profile.get("website")],
        *([["Identificador LEI",issuer["lei"]],["Estado de entidad",issuer.get("status")],
           ["Inscripción legal",issuer.get("registration_id")]] if issuer else []),
    ],[1,2])
    if profile.get("description"):
        excerpt = " ".join(profile["description"].split()[:24])
        book.text("Extracto del perfil empresarial: "+excerpt+"…")
    book.text("El mercado identifica la cotización. La diversificación económica depende de la región de ventas, insumos y centros de operación.",small=True)

    book.page("Gobierno","Dirección ejecutiva publicada por el proveedor y documentos para contrastarla.")
    leadership = profile.get("officers") or []
    book.table(["Nombre","Cargo declarado","Ejercicio de remuneración"],[
        [row["name"],row.get("title") or row.get("role") or "N/D",
         str(int(row["fiscal_year"])) if row.get("fiscal_year") else "N/D"]
        for row in leadership[:9]
    ] or [["N/D","Directorio ejecutivo sin datos","N/D"]],[1.3,2,1])
    for row in filings:
        if row["form"]=="DEF 14A":
            book.text(f"Proxy SEC {row['date']} | {row['url']}",small=True)
            break
    book.text("Revisión pendiente: permanencia del CEO, cambios en la dirección, independencia del consejo, incentivos plurianuales y asignación de capital.")
    book.text("La tabla reproduce cargos publicados. Comprueba el poder de voto y el mandato en el documento del emisor.",small=True)

    book.page("Negocio","Ingresos, rentabilidad operativa y calidad de caja del ejercicio disponible.")
    book.table(["Indicador","Medida","Lectura"],[
        ["Ingresos",million(m.get("revenue"))+" M "+cur,"Escala de actividad"],
        ["Margen operativo",pct(m.get("operating_margin")),"Resultado operativo / ingresos"],
        ["Margen neto",pct(m.get("net_margin")),"Beneficio / ingresos"],
        ["Margen de caja operativa",pct(m.get("cfo_margin")),"CFO / ingresos"],
        ["Margen tras capex",pct(m.get("fcf_margin")),"(CFO - capex) / ingresos"],
        ["Crecimiento anual de ingresos",pct(m.get("revenue_growth")),"Dos cierres comparables"],
    ],[1.5,1,2])
    book.plot([(y["period_end"][:4],y["values"].get("revenue",0)/1e6) for y in reversed(periods[:10])
               if "revenue" in y["values"]],f"Ingresos históricos, millones de {cur}")
    book.text("Contrastar composición de ingresos, poder de fijación de precios y dependencia de productos o clientes cuando se disponga de divulgación segmentada.")

    book.page("Sector","La referencia mide comportamiento bursátil y ayuda a contextualizar la tesis.")
    book.table(["Elemento","Resultado"],[
        ["Actividad",profile.get("industry") or profile.get("sector")],
        ["Referencia de mercado",reference.get("symbol")],["Divisa de referencia",reference.get("currency")],
        ["Sesiones emparejadas",fmt(reference.get("observations"),0)],["Beta respecto a referencia",fmt(reference.get("beta"))],
        ["Volatilidad activa",pct(reference.get("active_volatility"))],["Inicio",reference.get("start")],["Fin",reference.get("end")],
    ],[1.4,2])
    book.text("Verificar cuota de mercado, concentración de clientes y sensibilidad macro con informes sectoriales o de emisores comparables. El índice mide riesgo de mercado.")
    if reference.get("source"):
        book.text(reference["source"],small=True)

    book.page("Integridad","Disponibilidad por partida y periodo. O = observado. D = derivado.")
    matrix_fields = list(ANNUAL_FIELDS)[:12]
    visible_years = periods[:6]
    book.table(["Partida"]+[y["period_end"][:4] for y in visible_years] or ["Partida"],[
        [ANNUAL_FIELDS[key]]+["N/D" if key not in y["values"] else "D" if key in y.get("derivations", {})
                             else "O" for y in visible_years] for key in matrix_fields
    ],[2.6]+[1]*len(visible_years))
    book.text(f"Disponibilidad de {len(ctl.get('coverage_indicators',[])) or 10} indicadores: {pct(ctl.get('coverage'))}. Balance: {ctl.get('balance')}. Incidencias: "+
              (", ".join(ctl.get("conflicting_fields") or []) or "sin discrepancias de proveedor detectadas en partidas comparadas")+".")
    book.text("El cruce de fuentes requiere divisa compatible, cierre conciliado y observaciones coincidentes.",small=True)

    book.page("Contabilidad","Histórico de ingresos, resultado operativo y beneficio.")
    annual_table(book,periods,["revenue","ebit","net_income"],cur)
    book.plot([(y["period_end"][:4],y["values"]["ebit"]/1e6) for y in reversed(periods[:10]) if "ebit" in y["values"]],
              f"Resultado operativo, millones de {cur}")
    book.text("Los cambios de perímetro, moneda y presentación pueden alterar la lectura del crecimiento. Examina la procedencia por ejercicio.",small=True)

    book.page("Contabilidad","Patrimonio, obligaciones y control independiente del balance.")
    annual_table(book,periods,["assets","liabilities","equity","common_equity"],cur)
    a = current["values"]
    gap = a["assets"]-a["liabilities"]-a["equity"] if {"assets","liabilities","equity"}<=a.keys() else None
    book.table(["Control de cierre","Resultado"],[
        ["Cierre seleccionado",current.get("period_end")],
        ["Activos - pasivos - patrimonio",million(gap)+" M "+cur],
        ["Conciliación",current.get("balance")],["Fecha de publicación",current.get("published_on")],
    ],[1.7,2])
    book.text("El patrimonio común sirve para cálculos que corresponden a accionistas ordinarios. El patrimonio consolidado incorpora participaciones no controladoras.",small=True)

    book.page("Contabilidad","Caja operativa, reinversión y flujo posterior a capex.")
    annual_table(book,periods,["cfo","capex","depreciation"],cur)
    book.plot([(y["period_end"][:4],(y["values"]["cfo"]-y["values"]["capex"])/1e6) for y in reversed(periods[:10])
               if {"cfo","capex"}<=y["values"].keys()],f"CFO - capex, millones de {cur}")
    book.text("Conversión de cinco ejercicios: "+fmt(m.get("fcf_conversion"))+
              ". Se usa la caja acumulada tras capex y el beneficio neto acumulado positivo.")

    book.page("Solvencia","Estructura financiera y medidas de cobertura disponibles.")
    annual_table(book,periods,["debt","cash","current_assets","current_liabilities"],cur)
    book.table(["Métrica","Lectura"],[
        ["Ratio corriente",fmt(m.get("current_ratio"))],["Caja / pasivo corriente",fmt(m.get("cash_only_ratio"))],
        ["Deuda / activos",pct(m.get("debt_to_assets"))],["Deuda neta / EBITDA",fmt(m.get("net_debt_to_ebitda"))],
    ],[1.5,1.1])
    book.text("Revisar vencimientos, garantías y arrendamientos en notas. Los indicadores de solvencia requieren partidas compatibles.",small=True)

    book.page("Retornos","Medidas sobre capital invertido y variaciones de varios ejercicios.")
    book.table(["Métrica","Valor","Definición"],[
        ["ROE",pct(m.get("roe")),"Beneficio / patrimonio común"],["ROIC",pct(m.get("roic")),"NOPAT / capital invertido medio"],
        ["ROIIC 3Y",pct(m.get("roiic_3y")),"Variación NOPAT / variación de capital de tres años"],
        ["ROIIC 5Y",pct(m.get("roiic_5y")),"Variación NOPAT / variación de capital de cinco años"],
        ["ROIC - descuento",pp(m.get("roic_spread")),"ROIC menos la tasa de escenario del DCF"],
    ],[1,1,2.3])
    relevant = periods[:6]
    book.table(["Cierre","NOPAT (M)","Capital invertido (M)","Caja tras capex (M)"],[
        [period["period_end"],million(nopat(numbers)),million(invested(numbers)),
         million(numbers["cfo"]-numbers["capex"]) if {"cfo","capex"}<=numbers.keys() else "N/D"]
        for period in relevant for numbers in [period["values"]]
    ] or [["N/D"]*4])
    book.text("Capital invertido = patrimonio consolidado + deuda - caja - inversiones financieras corrientes observadas. NOPAT = EBIT multiplicado por (1 - tasa fiscal observada).")
    book.text("La ventana de ROIIC exige periodos consecutivos y un aumento de capital superior al 1 % de la base. Las adquisiciones pueden cambiar el denominador.")

    liquidity_basis = {
        "MEAN_DAILY_CLOSE_TIMES_VOLUME_AT_QUOTE_FX":"Media de cierre × volumen de 20 sesiones, al tipo de cambio de la valoración",
        "MEAN_DAILY_EUR_CLOSE_TIMES_VOLUME":"Media de cierre en EUR × volumen de 20 sesiones",
    }.get(snapshot.get("liquidity_basis"),"Volumen medio de 20 sesiones por el precio de la valoración")
    book.page("Mercado","Precio observado y múltiplos sobre estados conciliados.")
    book.table(["Métrica","Dato","Base"],[
        ["Cotización",market_value,q.get("provider")],
        ["Fecha de precio",quote_timestamp,"Marca temporal de la fuente"],
        ["PER",fmt(m.get("price_earnings")),"Capitalización / beneficio positivo"],
        ["Precio / valor contable",fmt(m.get("price_book")),"Capitalización / patrimonio común positivo"],
        ["Liquidez diaria aproximada",million(m.get("daily_turnover_eur"))+" M EUR",liquidity_basis],
        ["Capitalización",million(m.get("market_cap_eur"))+" M EUR","Cantidad actual de acciones, precio y FX"],
    ],[1.4,1,1.8])
    if snapshot.get("fx"):
        fx = snapshot["fx"]
        book.text(f"EUR por unidad de {market_label}: {fx.get('eur_per_unit','N/D')} ({fx.get('date','N/D')}).")
    book.text("Contrasta los múltiplos con el crecimiento, la composición del beneficio y el ciclo sectorial.",small=True)

    book.page("Valoración","Hipótesis explícitas y tratamiento de partidas sin observación.")
    book.table(["Supuesto","Valor"],[
        ["Método",v.get("method")],["Tasa de descuento",pct(model.get("discount_rate"))],
        ["Crecimiento terminal",pct(model.get("terminal_growth"))],["Horizonte",fmt(model.get("years"),0)],
        ["Crecimiento de previsión",pct(model.get("growth"))],["Margen operativo",pct(model.get("operating_margin"))],
        ["Tasa fiscal efectiva",pct(model.get("tax_rate"))],["Reinversión / ingresos",pct(model.get("net_reinvestment_ratio"))],
        ["Capital circulante",model.get("working_capital_basis")],["Variación circulante",million(model.get("working_capital_change"))+" M "+cur],
        ["Acciones en el denominador",fmt(model.get("shares"),0)],["Naturaleza de descuento",model.get("discount_basis")],
        ["Inversiones financieras corrientes",million(model.get("short_term_investments"))+" M "+cur],
        ["Base de inversiones financieras",model.get("liquid_investments_basis")],
    ],[1.4,2])
    if v.get("reason"):
        book.text(v["reason"])
    book.text("La tasa es un parámetro editable. La diferencia respecto al crecimiento terminal condiciona la robustez del resultado.",small=True)
    if model.get("working_capital_definition"):
        book.text(model["working_capital_definition"]+". "+model["bridge_definition"],small=True)

    book.page("Valoración","Series proyectadas con los conductores del escenario central.")
    projections = v.get("projections") or []
    fields = ["revenue","fcff","present_value"] if v.get("method")!="RESIDUAL_INCOME" else ["book","residual_income","present_value"]
    book.table(["Año"]+["Ingresos" if k=="revenue" else "Valor presente" if k=="present_value"
                         else k.replace("_"," ").upper() for k in fields],[
        [row["year"]]+[million(row.get(k)) for k in fields] for row in projections
    ] or [["N/D"]*4])
    book.text(f"Importes en millones de {cur}. En FCFF se descuenta cada flujo por (1 + tasa) elevado al año.",small=True)
    if len(projections)<12:
        book.plot([(row["year"],row[fields[1]]/1e6) for row in projections if fields[1] in row],
                  f"Proyección anual, millones de {cur}")

    book.page("Valoración","Puente de empresa a patrimonio, escenarios y peso del terminal.")
    scenarios = v.get("scenarios") or {}
    book.table(["Escenario","EV (M)","Patrimonio (M)","Valor / acción","Terminal / EV"],[
        [key,million(row.get("ev")),million(row.get("equity")),fmt(row.get("price")),pct(row.get("terminal_share"))]
        for key in ("BAJISTA", "BASE", "ALCISTA", "AJUSTADO") if (row := scenarios.get(key)) is not None
    ] or [["N/D"]*5],[1.1,1,1,1.15,1.1])
    if v.get("method")=="RESIDUAL_INCOME":
        book.text(f"Divisa {cur}. Patrimonio común observado más valor presente de ingresos residuales; se usa coste de capital propio. No se resta deuda bancaria como deuda industrial.")
    else:
        book.text(f"Divisa {cur}. El puente resta deuda neta del valor empresa. En el escenario base la deuda neta utilizada asciende a "+
                  million(model.get("net_debt"))+" millones.")
    base = scenarios.get("BASE")
    if base:
        scenario_fields = [("roe","ROE"),("discount_rate","Coste propio")] if v.get("method")=="RESIDUAL_INCOME" else [("growth","Crecimiento"),("margin","Margen"),("discount_rate","Descuento")]
        book.table(["Variable","Bajista","Base","Alcista"],[
            [label]+[pct(scenarios[key].get(field)) for key in ["BAJISTA","BASE","ALCISTA"]]
            for field,label in scenario_fields
        ])
        book.text("La dispersión de los escenarios combina crecimiento, margen y descuento. Los supuestos completos están en el snapshot.")
    sensitivity = v.get("sensitivity") or []
    if sensitivity:
        terminal_cases = sorted({row["terminal_growth"] for row in sensitivity})
        book.headline("Valor por acción según descuento y crecimiento terminal")
        book.table(["Descuento / g"]+[pct(rate) for rate in terminal_cases],[
            [pct(rate)]+[fmt(row["price"]) for row in sensitivity if row["discount_rate"]==rate]
            for rate in sorted({row["discount_rate"] for row in sensitivity})
        ])

    book.page("Escenarios","Distribución de resultados del DCF bajo perturbaciones de sus supuestos.")
    mc = v.get("uncertainty") or {}
    intervals = mc.get("central_intervals", {})
    book.table(["Estadístico","Medida"],[
        ["P10 / P50 / P90, " + cur, " / ".join(fmt(mc.get(key)) for key in ("p10", "p50", "p90"))],
        *[[f"Intervalo central {level} %, {cur}", " a ".join(fmt(value) for value in intervals[level])]
          for level in ("90", "95", "99") if level in intervals],
        ["Muestras aceptadas / intentos",fmt(mc.get("accepted"),0)+" / "+fmt(mc.get("draws", model.get("simulations")),0)],
        ["Rechazo de simulaciones",fmt(mc["rejected"]*100,2)+" %" if "rejected" in mc else "N/D"],
        ["Proporción simulada debajo del mercado",pct(mc.get("below_market"))],
        ["Anchura económica P10–P90 / referencia",pct(mc.get("relative_interval_width"))],
        ["Estabilidad numérica entre submuestras",pct(mc.get("numerical_median_dispersion",mc.get("median_dispersion")))],["Semilla",fmt(model.get("seed"),0)],
    ],[2,1])
    book.plot([(fmt(row["midpoint"],0),row["count"]) for row in mc.get("central_histogram",[])],
              f"Frecuencia entre P1 y P99. Eje horizontal en {cur} por acción.", bars=True)
    if mc.get("shock_standard_deviations"):
        shocks = mc["shock_standard_deviations"]
        book.text("Desviaciones de los supuestos (puntos porcentuales): " + "; ".join(
            str(key).replace("_"," ")+" "+pp(amount) for key,amount in shocks.items()) +
            ". El modelo FCFF incluye dependencia entre crecimiento y margen.",small=True)
    book.text("Los intervalos dependen de los supuestos del DCF. La dispersión entre submuestras mide estabilidad numérica.",small=True)

    book.page("Mercado","Serie de cierres y magnitud de la caída desde máximos recientes.")
    book.plot([(row["date"],row["close"]) for row in snapshot.get("sparkline",[])],f"Últimos cierres nominales, {market_label}")
    book.table(["Señal observada","Resultado"],[
        ["Retorno 20 sesiones",pct(signals.get("return_20"))],["Retorno 63 sesiones",pct(signals.get("return_63"))],
        ["Retorno 252 sesiones",pct(signals.get("return_252"))],["Caída desde máximo",pct(signals.get("peak_to_last"))],
        ["Sesiones del rango",fmt(signals.get("days_52w"),0)],
    ],[1.7,1])
    book.plot([(row["date"],row["volume"]/1e6) for row in snapshot.get("sparkline",[]) if row.get("volume") is not None],
              "Volumen diario, millones de unidades")
    book.text("Financial Hub ajusta los cierres por splits. Las señales usan retornos filtrados y el riesgo conserva los movimientos originales.",small=True)

    book.page("Riesgo","Riesgo ex post estimado a partir de retornos diarios ajustados.")
    book.table(["Métrica","Resultado","Cálculo"],[
        ["Observaciones",fmt(risk.get("observations"),0),"Retornos válidos"],
        ["Volatilidad",pct(risk.get("annualized_volatility")),"Desviación diaria × raíz(252)"],
        ["Caída máxima",pct(risk.get("max_drawdown")),"Mínimo relativo al máximo acumulado"],
        ["VaR diario",pct(risk.get("var")),"Cuantil histórico de pérdidas al nivel indicado"],
        ["Expected shortfall",pct(risk.get("expected_shortfall")),"Promedio de pérdidas en la cola"],
        ["Retorno anualizado",pct(risk.get("annualized_return")),"Capital compuesto anual equivalente"],
        ["Sharpe frente a cero",fmt(risk.get("sharpe_zero")),"Retorno medio / desviación; anualizado"],
        ["Nivel de confianza",pct(risk.get("confidence")),"Mismo nivel para VaR y ES"],
        *([["VaR / ES diario al 99 %",pct(risk.get("var_99"))+" / "+pct(risk.get("expected_shortfall_99")),
            "Cola empírica con peso fraccional en el corte"],
           ["Sortino / Calmar",fmt(risk.get("sortino_zero"))+" / "+fmt(risk.get("calmar")),
            "Respecto a cero y al drawdown, respectivamente"],
           ["Recuperación media",fmt(risk.get("mean_recovery_sessions"),1),"Sesiones de episodios cerrados"]]
          if "var_99" in risk else []),
    ],[1.4,1,1.9])
    book.text("La rotación, el diferencial de ejecución, la liquidez y los saltos de mercado pueden aumentar las pérdidas efectivas.")

    book.page("Riesgo","Covarianza anualizada y correlación con la referencia, emparejadas por sesión.")
    for label,field in [("Correlación","correlation"),("Covarianza","covariance")]:
        book.headline(label)
        symbol = reference.get("symbol") or "Referencia"
        matrix = reference.get(field)
        book.table(["Instrumento",snapshot["symbol"],symbol],[
            [key]+[fmt(value,4) for value in matrix[i]] for i,key in enumerate([snapshot["symbol"],symbol])
        ] if matrix else [[snapshot["symbol"],"N/D","N/D"],[symbol,"N/D","N/D"]])
    book.text(f"Sesiones compartidas: {fmt(reference.get('observations'),0)}. Ventana: "+
              f"{reference.get('start') or 'N/D'} a {reference.get('end') or 'N/D'}.")

    book.page("Señales","Los indicios son observaciones reproducibles con una hipótesis de revisión asociada.")
    indications = [
        ["Caja operativa",pct(m.get("cfo_margin")),"Comprobar recurrencia y circulante"],
        ["Conversión de caja 5Y",fmt(m.get("fcf_conversion")),"Contrastar capex de mantenimiento y crecimiento"],
        ["ROIIC 5Y",pct(m.get("roiic_5y")),"Separar adquisiciones y cambios de perímetro"],
        ["Caída frente a máximo",pct(signals.get("peak_to_last")),"Investigar si el descenso refleja un deterioro de beneficios"],
        ["Margen de seguridad",pct(m.get("margin_of_safety")),"Probar márgenes y financiación adversos"],
        ["Beta de mercado",fmt(reference.get("beta")),"Revisar independencia respecto a otros activos"],
    ]
    book.table(["Indicio","Dato","Siguiente contraste"],indications,[1.25,1,2.6])
    book.text("Una combinación de indicios compatibles mejora la trazabilidad. La confirmación requiere contrastes independientes.")

    book.page("Juicio","Hipótesis cualitativas condicionadas por las cifras y los documentos accesibles.")
    hypothesis = []
    if (m.get("cfo_margin") or 0)>.10:
        hypothesis.append("Favorable: la caja operativa observada supera el 10 % de ingresos. Verificar estabilidad a través del ciclo.")
    if (m.get("revenue_growth") or 0)<0:
        hypothesis.append("Riesgo: los ingresos se contrajeron en la comparación anual. Examinar volumen, precio y efecto divisa.")
    if (signals.get("peak_to_last") or 0)>=.18:
        hypothesis.append("Hipótesis de recuperación: el precio se alejó al menos 18 % del máximo observado. Buscar el catalizador en comunicaciones del emisor.")
    if (m.get("margin_of_safety") or 0)>=.30:
        hypothesis.append("Hipótesis value: el escenario central deja al menos 30 % de margen de seguridad. Repetir con márgenes operativos inferiores.")
    if (m.get("net_debt_to_ebitda") or 0)>3:
        hypothesis.append("Riesgo de balance: deuda neta superior a tres veces EBITDA. Revisar calendario de refinanciación.")
    for line in hypothesis or ["El conjunto de indicadores disponible deja la tesis cualitativa abierta. Se requiere evidencia adicional del emisor."]:
        book.text(line)
    book.table(["Dimensión","Pendiente de contraste"],[
        ["Dirección","Trayectoria, sucesión, remuneración y decisiones de inversión"],
        ["Mercado","Competidores, barreras de entrada y regulación"],
        ["Ejecución","Canales, precios, clientes y expansión"],
        ["Noticias","Hechos recientes, fecha, relevancia y fuente primaria"],
    ],[1,2.8])

    book.page("Gestor","Evaluación de los filtros del gestor simulado sobre este snapshot.")
    book.table(["Estrategia","Resultado","Controles destacados"],[
        [STRATEGY_LABELS[s["strategy"]],"Elegible" if s["eligible"] else "Pendiente",_reasons(s["reasons"])]
        for s in decision["strategies"]
    ],[1.15,1,3])
    checks = decision["checks"][:9]
    if checks:
        book.table(["Filtro","Estado","Dato / umbral"],[
            [row["code"].replace("_"," "),row["state"],fmt(row.get("actual"))+" / "+fmt(row.get("required"))]
            for row in checks
        ],[1.6,1,1.2])
    book.text("El trabajador comprueba de nuevo precio, FX, capital, exposiciones y posición existente en el momento de registrar una compra simulada.",small=True)

    book.page("Fuentes","Orígenes del precio, los estados y los documentos que respaldan la investigación.")
    base_sources = [("Precio",q.get("source")),("Perfil",profile.get("source")),("Referencia",reference.get("source")),
                    ("FX",(snapshot.get("fx") or {}).get("source"))]
    if issuer:
        base_sources.insert(0,("Identidad legal",issuer["source"]))
    annual_sources = list(dict.fromkeys(f["source"] for y in periods for f in y["observations"].values()))
    book.table(["Uso","URL o serie"],base_sources+[("Partidas anuales",url) for url in annual_sources[:4]],[1,3.4])
    book.table(["Documento","Fecha","Referencia SEC"],[
        [row["form"],row["date"],row["url"]] for row in filings[:5]
    ] or [["N/D","N/D","No se pudo asociar un expediente SEC a esta cotización."]],[1,1.15,4.2])
    book.text("Las observaciones restantes están disponibles en el JSON y en la pestaña de procedencia.",small=True)
    financial_hub_sources(book, snapshot)

    book.page("Auditoría","Datos que permiten repetir los cálculos y localizar faltantes.")
    book.table(["Control","Registro"],[
        ["Identificador",snapshot["id"]],["Fecha de captura",snapshot["as_of"]],
        ["Versión",snapshot.get("version")],["Histórico Parquet",snapshot.get("history_ref")],
        ["Partidas por primer ejercicio",len(current.get("observations",{}))],
        ["Ejercicios capturados",len(periods)],["Publicación fechada","Sí" if ctl.get("publication_dated") else "No observada"],
        ["Control de consistencia","Revisar campos, unidades, fechas y trazas Financial Hub"],
    ],[1.3,2.8])
    for warning in snapshot.get("warnings",[])[:4]:
        book.text(str(warning)[:220],small=True)
    book.text("El PDF, Excel y JSON se vinculan a la misma observación de investigación. El análisis puede reproducirse desde los supuestos, cierres, fuentes y reglas de esta versión.")
    sector_appendix(book,snapshot,scope)
    memorandum_appendix(book,snapshot,filters,decision)
    financial_hub_appendix(book, snapshot)
    mathematical_review_appendix(book, snapshot, math_review)
    if snapshot.get("hub_parameters"):
        from .hub_appendix import append_calculations
        return append_calculations(book, snapshot, math_review, decision)
    return book.finish()


def mathematical_review_appendix(book, snapshot, review):
    valuation = snapshot.get("valuation") or {}
    assumptions = valuation.get("assumptions") or {}
    projections = valuation.get("projections") or []
    scenarios = valuation.get("scenarios") or {}
    currency = snapshot.get("reporting_currency") or "N/D"
    book.page("Aprobación matemática", "Reejecución de identidades desde el mismo snapshot.",
              title="Revisión matemática y cálculos")
    book.headline("Estado de aprobación")
    book.text("APROBADO" if review["delivery_allowed"] else
              "RECHAZADO: no se entrega una decisión como aprobada mientras falten procedencia Financial Hub exclusiva o trazas verificables.")
    book.table(["Control", "Estado", "Resultado recibido", "Resultado recalculado", "Error / tolerancia"], [
        [row["code"], row["status"], fmt(row.get("actual"), 8), fmt(row.get("expected"), 8),
         (fmt(row.get("absolute_error"), 10)+" / "+fmt(row.get("tolerance"), 10)
          if row.get("absolute_error") is not None else "N/D")]
        for row in review.get("checks", [])
    ] or [["Sin trazas", "MISSING_TRACE", "N/D", "N/D", "N/D"]], [1.35, .7, 1, 1, 1.15])
    audit = snapshot.get("pre_delivery_audit") or {}
    if audit:
        book.headline("Revisión de tesis, subjetividad y fallos")
        for field, title in (("thesis_review", "Tesis"), ("subjectivity_review", "Subjetividad"),
                             ("failure_review", "Modos de fallo")):
            item = audit.get(field) or {}
            evidence = item.get("evidence") or []
            book.text(f"{title}: {item.get('status', 'SIN REVISAR')}. " +
                      "; ".join(str(value)[:220] for value in evidence[:8]))
        models = audit.get("independent_models") or {}
        if models and not snapshot.get("hub_parameters"):
            book.table(["Familia", "Estado", "Resultado conservado"], [
                [name, row.get("status"), str(row.get("result", ""))[:700]]
                for name, row in sorted(models.items())
            ], [1, .9, 3])
        synthesis = audit.get("agent_synthesis") or {}
        book.text("Síntesis de agentes: " + str(synthesis.get("status", "SIN REVISAR")) +
                  ". Modelos incluidos: " + ", ".join(synthesis.get("included_models", [])))
    if projections:
        book.headline("Proyección base reproducible")
        if valuation.get("method") == "FCFF":
            rate = scenarios.get("BASE", {}).get("discount_rate") or 0
            rows = [[r.get("year"), million(r.get("revenue")), pct(r.get("growth")),
                     pct(r.get("operating_margin")), pct(r.get("reinvestment_ratio")),
                     million(r.get("fcff")), fmt(1/(1+rate)**r["year"], 8),
                     million(r.get("present_value"))] for r in projections]
            book.table(["Año", "Ingresos M", "g", "Margen", "Reinversión", "FCFF M", "Factor descuento", "VP FCFF M"],
                       rows, [.45, .75, .5, .6, .7, .7, .85, .75])
            book.text("FCFF = ingresos × (margen operativo × (1 − tasa fiscal) − reinversión). VP = FCFF / (1 + tasa de descuento)^año.")
            base = scenarios.get("BASE") or {}
            terminal_growth = assumptions.get("terminal_growth")
            terminal_margin = assumptions.get("terminal_margin")
            tax_rate = assumptions.get("tax_rate")
            roic = assumptions.get("terminal_roic")
            reinvestment = assumptions.get("net_reinvestment_ratio")
            if projections and all(isinstance(v, (int, float)) for v in
                                   (rate, terminal_growth, terminal_margin, tax_rate, roic, reinvestment)):
                from finding_alphas.research.valuation import _terminal_reinvestment
                last_revenue = projections[-1]["revenue"]
                terminal_ratio = float(_terminal_reinvestment(0 if assumptions.get("forecast_plan") else reinvestment,
                                                              terminal_growth, terminal_margin, tax_rate, roic))
                terminal_fcff = last_revenue*(1+terminal_growth)*(terminal_margin*(1-tax_rate)-terminal_ratio)
                terminal_value = terminal_fcff/(rate-terminal_growth)
                book.table(["Cálculo terminal", "Valor"], [
                    ["Ingresos año final", million(last_revenue)], ["Crecimiento terminal", pct(terminal_growth)],
                    ["Margen terminal", pct(terminal_margin)], ["Reinversión terminal", pct(terminal_ratio)],
                    ["FCFF terminal", million(terminal_fcff)], ["Valor terminal antes de descuento", million(terminal_value)],
                    ["VP terminal guardado", million(base.get("terminal_pv"))],
                    ["VP de flujos explícitos", million(sum(r.get("present_value", 0) for r in projections))],
                    ["EV recalculado", million(sum(r.get("present_value", 0) for r in projections)+base.get("terminal_pv", 0))],
                ], [2, 1])
        elif valuation.get("method") == "RESIDUAL_INCOME":
            book.table(["Año", "Patrimonio inicial M", "ROE", "Ingreso residual M", "VP M"], [
                [r.get("year"), million(r.get("book")), pct(r.get("roe")),
                 million(r.get("residual_income")), million(r.get("present_value"))] for r in projections
            ], [.5, 1, .6, 1, .8])
            book.text("Ingreso residual = patrimonio inicial × (ROE − coste de capital propio). VP = ingreso residual / (1 + coste)^año.")
    scenarios = valuation.get("scenarios") or {}
    if scenarios:
        book.headline("Puentes por escenario")
        book.table(["Escenario", "EV M", "Terminal VP M", "Patrimonio M", "Acciones", "Precio / acción"], [
            [name, million(row.get("ev")), million(row.get("terminal_pv")), million(row.get("equity")),
             fmt(assumptions.get("shares"), 0), fmt(row.get("price"))]
            for name, row in scenarios.items()
        ], [.8, .75, .85, .85, .75, .9])
    if valuation.get("sensitivity"):
        book.headline("Sensibilidad calculada")
        book.table(["Descuento", "Crecimiento terminal", "Valor por acción"], [
            [pct(row.get("discount_rate")), pct(row.get("terminal_growth")), fmt(row.get("price"))]
            for row in valuation["sensitivity"]
        ], [1, 1.2, 1])
    uncertainty = valuation.get("uncertainty") or {}
    if uncertainty:
        book.headline("Simulación y diagnósticos")
        book.table(["Medida", "Valor", "Definición"], [
            ["Intentos / aceptados", f"{fmt(uncertainty.get('draws'),0)} / {fmt(uncertainty.get('accepted'),0)}", "Muestras válidas del DCF"],
            ["Media simulada", fmt(uncertainty.get("simulated_mean")), "Media de valores por acción"],
            ["P10 / P50 / P90", " / ".join(fmt(uncertainty.get(k)) for k in ("p10","p50","p90")), "Cuantiles de la simulación"],
            ["Fracción bajo mercado", pct(uncertainty.get("below_market")), "Simulaciones por debajo del precio comparable"],
            ["Rechazo de dominio", pct(uncertainty.get("rejected")), "Fracción excluida por restricciones del modelo"],
        ], [1.2, 1, 2.2])
    captures = (snapshot.get("financial_hub_mcp") or {}).get("captures", [])
    if captures:
        book.headline("Procedencia de entradas")
        book.table(["Herramienta MCP", "Captura UTC", "SHA-256"], [
            [row.get("tool"), row.get("captured_at"), row.get("sha256")]
            for row in captures
        ], [1, 1.35, 2])
    book.text("Las filas muestran los cálculos conservados en el expediente y sus comprobaciones independientes. Una salida de escenario o una simulación no demuestra rentabilidad futura.", small=True)


def financial_hub_sources(book, snapshot):
    hub = snapshot.get("financial_hub")
    if not hub:
        return
    book.headline("Financial Hub Pro")
    book.table(["Consulta", "Enlace"], hub["links"], [1, 2.4])
    book.text(STATUS_LABELS[hub["status"]])
    if hub.get("issue"):
        book.text(hub["issue"], small=True)
    if hub.get("link_note"):
        book.text(hub["link_note"], small=True)


def financial_hub_appendix(book, snapshot):
    hub = snapshot.get("financial_hub")
    if not hub or hub["status"] != "IMPORTED":
        return
    book.page("Fuentes", "Fecha de observación: " + hub["observed_at"], title="Financial Hub Pro")
    for section in hub.get("tables", []):
        book.headline(section["title"])
        book.table(["Origen"], [[section["source"]]])
        book.table(section["columns"], section["rows"])
    for chart in hub.get("charts", []):
        image_chart = "png_base64" in chart
        height = min(book.inner * chart["height"] / chart["width"], 310) if image_chart else 156
        if book.y < 160 + height:
            book.continuation()
        book.headline(chart["title"])
        book.table(["Origen"], [[chart["source"]]])
        if image_chart:
            book.image(b64decode(chart["png_base64"]), chart["width"], chart["height"])
            book.text(chart["credit"], small=True)
        else:
            book.plot(chart["points"], "Unidad: " + chart["unit"])


def memorandum_appendix(book,snapshot,filters,decision):
    from finding_alphas.research.memorandum import investment_memo
    memo=snapshot.get("investment_memo") or investment_memo(snapshot,filters,decision=decision)
    book.page("Memoria","Tesis, objeciones y condiciones de invalidación",title="Memoria de inversión")
    if not snapshot.get("investment_memo"):book.text("Reevaluación de cifras archivadas con la política actual. No se atribuye esta memoria a la decisión histórica original.",small=True)
    for line in memo["narrative"]:book.text(line)
    arguments=memo["supporting_arguments"]+memo["challenging_arguments"]+memo["other_arguments"]
    if arguments:
        book.table(["Argumento","Observación","Implicación"],[[r["title"],r.get("observed_text") or fmt(r["observed"],4),r["implication"]] for r in arguments],[1.2,1.05,2.1])
        periods=sorted({p for r in arguments for p in r.get("periods",[])})
        if periods:book.text("Ejercicios observados: "+", ".join(periods)+". Cobros e inventario comparan los dos últimos; el resto usa los periodos indicados en el JSON.",small=True)
    book.table(["Escenario","Valor por acción","Brecha frente al precio comparable"],[[r["name"],fmt(r["value_per_share"])+" "+str(r["currency"]),pct(r["value_gap"])] for r in memo["valuation_cases"]],[1,1.2,1.5])
    book.text("Las brechas son diferencias de valor condicionado, no retornos esperados de cotización.",small=True)
    book.page("Disciplina","Riesgo adverso y plan verificable de investigación",title="Qué invalidaría la tesis")
    book.table(["Condición","Contraste","Respuesta"],[[r["trigger"],r["measurement"],r["response"]] for r in memo["disconfirmers"]],[1.3,1.4,1.5])
    tails=memo.get("tail_scenarios") or {}
    if tails:book.table(["Shock conjunto","Valor por acción","Pérdida de valor frente al precio"],[[name,fmt(r["value_per_share"]),pct(r["loss_vs_reference"])] for name,r in tails.items()],[1.3,1,1.5])
    book.table(["Prioridad","Dato que buscar","Fuente"],[[r["priority"],r["question"],r["preferred_source"]] for r in memo["data_requests"]],[.5,2.5,1.3])
    documents=(snapshot.get("primary_evidence") or {}).get("documents",[])
    if documents:
        book.page("Documentos","Observaciones extractivas con origen y fecha",title="Evidencia primaria leída")
        for d in documents:
            book.text(d["url"],small=True)
            book.text("Obtenido: "+d["retrieved_at"]+". Alcance: "+d["extraction_scope"]+". Tipo: "+d.get("source_kind","Documento observado"),small=True)
            if d.get("pages_read"):book.text("Páginas leídas: "+", ".join(map(str,d["pages_read"]))+". Lectura parcial, no revisión completa.",small=True)
            book.text("Temas mencionados: "+(", ".join(d["topic_mentions"]) or "sin pasaje relevante detectado")+". Una mención no prueba materialización del riesgo.")
            book.text(d["excerpt"],small=True)
    for limitation in memo["limitations"]:book.text(limitation,small=True)


def sector_appendix(book,snapshot,scope):
    book.page("Especialización",scope["knowledge_status"],title="Análisis sectorial")
    book.table(["Dimensión","Marco de investigación"],[
        ["Tipo de activo",scope["asset_label"]],["Sector",scope["sector_label"]],
        ["Identificación",scope["basis"]],["Derechos económicos",scope["rights"]],
        ["Conductores del negocio",scope["drivers"]],["Evidencia necesaria",scope["evidence"]],
        ["Método y límites",scope["model"]],
    ],[1,3])
    book.text("Este módulo orienta la revisión. No acredita métricas sectoriales que no se hayan obtenido de documentos del emisor.",small=True)

    book.page("Fundamentales","Partidas adicionales observadas; no se sustituyen ausencias por cero.",title="Innovación, costes y circulante")
    periods = snapshot.get("annual") or []
    cur = snapshot.get("reporting_currency") or "N/D"
    fields = [("gross_profit","Beneficio bruto"),("research_development","I+D"),
              ("stock_compensation","Remuneración en acciones"),("interest_expense","Gastos por intereses"),
              ("inventory","Inventarios"),("receivables","Cuentas por cobrar")]
    book.table(["Partida (millones de "+cur+")"]+[r["period_end"] for r in periods[:4]],
        [[label]+[million(r["values"].get(key)) for r in periods[:4]] for key,label in fields],[2]+[1]*len(periods[:4]))
    metrics = snapshot.get("metrics") or {}
    book.table(["Métrica","Valor"],[
        ["Margen bruto",pct(metrics.get("gross_margin"))],["I+D / ingresos",pct(metrics.get("research_intensity"))],
        ["SBC / ingresos",pct(metrics.get("stock_compensation_to_sales"))],["EBIT / gasto de intereses",fmt(metrics.get("interest_coverage"))],
    ],[2,1])
    book.text("Las cifras proceden de partidas conciliadas. La I+D contabilizada como gasto no captura toda la inversión capitalizada; SBC no equivale por sí sola a dilución. No comparar estas medidas sin revisar normas contables y perímetro.",small=True)

    book.page("Diligencia","Vincular los conductores sectoriales a cifras y documentos con fecha.",title="Mapa de evidencia y catalizadores")
    book.table(["Pregunta","Documento y verificación pendiente"],[
        ["Cómo genera ingresos",scope["drivers"]],
        ["Qué puede invalidar la tesis",scope["evidence"]],
        ["Cómo valorar",scope["model"]],
        ["Próximo catalizador","Resultados, hitos operativos o decisión regulatoria. Fecha e impacto por verificar en fuente primaria."],
        ["Competencia","Comparables por producto, región y modelo económico. Cuotas de mercado y múltiplos requieren fecha y fuente común."],
        ["Escenario adverso","Demanda, precios, margen, reinversión, dilución y financiación. No atribuir probabilidades sin calibración."],
    ],[1,3])
    company = snapshot.get("company") or {}
    for label,url in [("Web del emisor",company.get("website")),("Perfil",company.get("source"))]:
        if url:
            book.table(["Punto de consulta","URL"],[[label,url]],[1,3])

    book.page("Integridad","Controles de interpretación y coherencia del mismo snapshot.",title="Lectura correcta de los resultados")
    audit = information_audit(snapshot)
    book.table(["Control","Estado","Interpretación"],[[r["code"],r["state"],r["detail"]] for r in audit["checks"]],[1, .6, 3])
    book.text("Potencial = estimación / precio comparable - 1. Margen de seguridad = 1 - precio / estimación. Sus denominadores son distintos; no intercambiar ambos porcentajes.")
    book.text("BASE es el escenario central; ALCISTA y BAJISTA son perturbaciones de supuestos; AJUSTADO usa crecimiento y margen más prudentes y mayor descuento. No es un precio ajustado por dividendos ni por inflación.")
    if scope["sector_key"] == "PHARMA":
        pharma_appendix(book,snapshot.get("biomedical") or {})


def pharma_appendix(book,data):
    book.page("Ciencia","Separar hipótesis biológica, evidencia clínica y derechos económicos.",title="Fármacos: biología y evidencia")
    book.table(["Concepto","Cómo interpretarlo"],[
        ["Diana y mecanismo","La diana es la entidad biológica; el mecanismo describe cómo la intervención modifica su actividad. No se deducen del nombre del producto."],
        ["PK y PD","PK describe exposición y evolución del fármaco en el organismo; PD describe efectos biológicos relacionados con esa exposición."],
        ["Traslación clínica","Cambiar un biomarcador no demuestra por sí solo beneficio clínico; contrastar población, comparador, endpoint, magnitud e incertidumbre."],
        ["Seguridad","Contrastar efectos adversos, abandonos, dosis y duración; eficacia y seguridad se evalúan conjuntamente."],
        ["Desarrollo","Las fases clínicas describen etapas de investigación. Fase III o ensayo completado no equivalen a aprobación ni a resultado positivo."],
        ["Economía","Patentes, exclusividad regulatoria, licencias, royalties, fabricación y reembolso requieren documentos propios."],
    ],[1,3])
    book.table(["Referencia primaria","URL"],[
        ["FDA: desarrollo clínico","https://www.fda.gov/patients/drug-development-process/step-3-clinical-research"],
        ["openFDA: límites de etiquetas SPL","https://open.fda.gov/apis/drug/label/"],
    ],[1,3])
    book.text(data.get("scope") or "No se han recuperado registros biomédicos para este snapshot. No hay moléculas ni mecanismos específicos verificados.",small=True)

    book.page("Pipeline","Registros con coincidencia del patrocinador principal; no prueba de propiedad.",title="Ensayos e indicaciones")
    for warning in data.get("warnings",[]):
        book.text(warning,small=True)
    trials = data.get("trials") or []
    book.table(["Registro","Fase / estado","Intervención e indicación"],[
        [r["nct"],", ".join(r["phases"])+" / "+str(r.get("status")),
         "; ".join(str(x.get("name")) for x in r["interventions"])+" | "+"; ".join(r["conditions"])] for r in trials
    ] or [["N/D","Sin registros conciliados","No implica ausencia de pipeline."]],[1,1.2,2.8])
    for r in trials:
        if book.y<260:
            book.continuation()
        book.headline(r["nct"])
        book.table(["Registro primario","URL"],[[r["nct"],r["source"]]],[1,3])
        book.text(str(r.get("title") or "Título no disponible"))
        book.text("Patrocinador: "+r["sponsor"]+". Actualización del registro: "+str(r.get("updated"))+". Resultados depositados: "+("sí" if r["has_results"] else "no"),small=True)
        outcomes = r.get("primary_outcomes") or []
        for outcome in outcomes:
            book.text("Endpoint primario publicado: "+str(outcome.get("measure"))+"; horizonte: "+str(outcome.get("timeFrame")),small=True)

    book.page("Biología","Extractos originales de etiquetas SPL; pueden estar en inglés y truncados.",title="Mecanismos y farmacología")
    book.text("Material para investigación empresarial. La presencia de una etiqueta no certifica aprobación ni propiedad del producto. No constituye orientación terapéutica.",small=True)
    labels = data.get("labels") or []
    if not labels:
        book.text("Sin etiquetas conciliadas. Diana, mecanismo, PK, PD e indicaciones específicas quedan pendientes de fuente primaria.")
    for label in labels:
        book.headline(" / ".join(label.get("brand") or label.get("generic") or ["Producto sin nombre"]))
        book.text("Genérico: "+", ".join(label.get("generic",[]))+". Fecha de etiqueta: "+str(label.get("effective")),small=True)
        book.table(["Etiqueta SPL","Fuente"],[["DailyMed",label["source"]]],[1,3])
        for field,title in [("mechanism","Mecanismo de acción"),("pharmacodynamics","Farmacodinámica"),
                            ("pharmacokinetics","Farmacocinética"),("indications","Indicaciones de la etiqueta"),("warnings","Advertencias")]:
            book.headline(title)
            book.text(label.get(field) or "No consta en el registro recuperado.",small=True)


def asset_dossier(book,snapshot,scope):
    book.page("Instrumento",snapshot.get("name") or snapshot["symbol"],title="Ficha del activo")
    q = snapshot.get("quote") or {}
    book.table(["Dato","Observación"],[
        ["Tipo",scope["asset_label"]],["Símbolo",snapshot["symbol"]],["Captura",snapshot["as_of"]],
        ["Precio",str(q.get("price") or "N/D")+" "+str(q.get("currency") or "")],
        ["Fecha del precio",q.get("observed_at")],["Derechos",scope["rights"]],
        ["Método adecuado",scope["asset_method"]],
    ],[1,3])
    book.text("La ficha conserva datos observados. La valoración contractual o del subyacente queda pendiente cuando faltan los términos específicos.")
    book.page("Mercado","Serie nominal; comprobar unidades y ajustes corporativos.",title="Precio y riesgo del activo")
    book.plot([(r["date"],r["close"]) for r in snapshot.get("sparkline",[])],"Cierres en moneda de cotización")
    book.table(["Métrica histórica","Valor"],[[key,str(value)] for key,value in snapshot.get("risks",{}).items()])
    book.page("Documentación",scope["knowledge_status"],title="Método, términos y fuentes")
    book.text(scope["rights"])
    book.text(scope["asset_method"])
    book.table(["Uso","Fuente"],[["Precio",q.get("source")],["Identificador del snapshot",snapshot["id"]]],[1,3])
    for warning in snapshot.get("warnings",[]):
        book.text(warning,small=True)
    financial_hub_sources(book, snapshot)
    financial_hub_appendix(book, snapshot)
    return book.finish()
