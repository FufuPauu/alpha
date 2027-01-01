"""Publish the audit narrative and the one-page executive summary from Python results."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime
from html import escape
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from finding_alphas.reporting.dossier import fmt, pct


RULES_FILE = Path(__file__).with_name("audit_rules.tsv")
SEC = "https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm"
APPLE = ("https://www.apple.com/newsroom/2026/04/"
         "tim-cook-to-become-apple-executive-chairman-john-ternus-to-become-apple-ceo/")
BLS = "https://www.bls.gov/cpi/factsheets/cpi-series-ids.htm"
NASDAQ = "https://www.nasdaq.com/nasdaq-system-hours-of-operation"
ES_PAPER = "https://sites.math.washington.edu/~rtr/papers/rtr187-CVaR2.pdf"
GLEIF = "https://www.gleif.org/en/lei-data/gleif-api"
WFE = "https://wfe-live.lon1.cdn.digitaloceanspaces.com/org_focus/storage/media/FY%202025%20Market%20Highlights%20Report_final2.pdf"
MISSING = "[DATO NO DISPONIBLE EN EL DOCUMENTO]"
SCORE = (("Identidad, procedencia y versiones",25,24,"UUID y Parquet verificables. Parte de las partidas procede de un agregador."),
         ("Aritmética y conciliación",25,24,"Estados y DCF reproducibles. Quedan indicadores sin tres métodos independientes."),
         ("Temporalidad y riesgo",20,9,"Se incluyó la barra de una sesión abierta y se usó una cola inclusiva."),
         ("Supuestos y cobertura económica",20,9,"Faltan WACC calibrado, inversiones no operativas y una política terminal de reinversión."),
         ("Comunicación e incertidumbre",10,6,"Se omitieron intervalos y la muestra Monte Carlo era insuficiente para el objetivo."))


def text_json(path: Path) -> dict:
    """Read the CLI or Python JSON encoding on either Windows or Unix."""
    data = path.read_bytes()
    return json.loads(data.decode("utf-16" if data.startswith(b"\xff\xfe") else "utf-8-sig"))


def md_table(headers: list[str], rows) -> str:
    """Create a portable Markdown table with escaped cell separators."""
    lines = [headers,["---"]*len(headers),*rows]
    return "\n".join("| " + " | ".join(str(value).replace("|","\\|") for value in row) + " |" for row in lines)


def num(value: float, digits: int = 2) -> str:
    return fmt(float(value),digits)


def prop(value: float, digits: int = 2) -> str:
    return num(value*100,digits)+" %"


def money(value: float) -> str:
    return num(value)+" USD"


def millions(value: float) -> str:
    return num(value/1e6,1)+" M USD"


def local(timestamp: str) -> str:
    return datetime.fromisoformat(timestamp).astimezone(ZoneInfo("Europe/Madrid")).strftime("%Y-%m-%d %H:%M:%S %Z")


def executive(p: dict, market: dict) -> list[tuple[str,str]]:
    """Build a single-page executive summary with the approved scope and quantified findings."""
    f, a = p["financial"],p["dossiers"]["AAPL"]
    m, r = a["new_mc"], a["risk"]
    score = sum(row[2] for row in SCORE)
    recent = market["depth"]
    baseline = recent["baseline"]["dated_quotes"]
    quote_factor = recent["dated_quotes"]/baseline if baseline else None
    return [
        ("Valoración",f"El DCF reproduce {money(f['base_price'])} por acción frente a {money(f['reported_price'])} de cotización observada. El diferencial es {prop(f['base_gap'])}. El escenario que incorpora los valores negociables del 10-K da {money(f['value_bridge_nwc'])}. El terminal aporta {prop(f['terminal_share'])} del valor empresa."),
        ("Integridad",f"La fiabilidad del dossier original es {score}/100 según la rúbrica de auditoría. Las diferencias contables y de proyección se cotejaron en {num(p['checks_count'],0)} controles. AAPL y MSFT incluían una barra intradía en el histórico de cierres. AAPL pasa de {num(a['observations_original'],0)} a {num(r['observations'],0)} retornos y su rentabilidad anualizada revisada es {prop(r['annualized_return'])}."),
        ("Incertidumbre",f"El modelo ejecutó {num(m['draws'],0)} iteraciones y aceptó {num(m['accepted'],0)}. La mediana fue {money(m['p50'])} y {prop(m['below_market'])} de las muestras quedaron bajo el precio observado. El drawdown máximo de AAPL fue {prop(r['max_drawdown'])}. La pérdida media de cola diaria al 99 % fue {prop(r['expected_shortfall_99'])}."),
        ("Alcance",f"El catálogo local registra {num(recent['listings'],0)} símbolos. Los símbolos con precio fechado en siete días pasaron de {num(baseline,0)} a {num(recent['dated_quotes'],0)} ({num(quote_factor,2)}×). GLEIF declara {num(recent['registry']['entities'],0)} entidades activas de categoría general consultables. Los dossiers de entidad legal identifican los datos pendientes de cotización y cuentas."),
    ]


def make_executive_pdf(path: Path, summary: list[tuple[str,str]], source: str) -> None:
    """Render the executive synthesis as an accessible, printable single A4 page."""
    navy, teal, ink, muted = map(colors.HexColor,("#162A43","#137166","#263D55","#516578"))
    title = ParagraphStyle("Title",fontName="Helvetica-Bold",fontSize=26,leading=31,textColor=navy)
    small = ParagraphStyle("Small",fontName="Helvetica",fontSize=9,leading=13,textColor=muted)
    label = ParagraphStyle("Section",fontName="Helvetica-Bold",fontSize=11,leading=15,textColor=teal)
    body = ParagraphStyle("Body",fontName="Helvetica",fontSize=11.2,leading=16.4,textColor=ink)
    target = SimpleDocTemplate(str(path),pagesize=A4,leftMargin=54,rightMargin=54,topMargin=59,bottomMargin=53,
                               title="Factor de cobertura y auditoría de AAPL",author="Finding Alphas")
    story = [Paragraph("FINDING ALPHAS / AUDITORÍA",label),Spacer(1,13),
             Paragraph("AAPL y cobertura de mercado",title),Spacer(1,9),
             Paragraph("Resumen ejecutivo · 2026-11-20",small),Spacer(1,25)]
    for heading,copy in summary:
        item = Table([[Paragraph(escape(heading),label)],[Paragraph(escape(copy),body)]],colWidths=[A4[0]-108])
        item.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,-1),colors.HexColor("#F0F5F6")),
            ("LEFTPADDING",(0,0),(-1,-1),14),("RIGHTPADDING",(0,0),(-1,-1),14),
            ("TOPPADDING",(0,0),(-1,0),11),("BOTTOMPADDING",(0,-1),(-1,-1),12)]))
        story.extend([item,Spacer(1,13)])
    story.extend([Spacer(1,3),Paragraph(f'<link href="{escape(source)}" color="#137166">10-K de Apple</link>'
        f' · <link href="{GLEIF}" color="#137166">GLEIF</link> · Captura de mercado y cálculos auditables en archivos adjuntos.',small)])
    target.build(story)


def publish(directory: Path) -> None:
    """Assemble the methodological report from the audited values and coverage evidence."""
    p = text_json(directory/"resultados.json")
    market = text_json(directory/"cobertura_mercado.json")
    with RULES_FILE.open(encoding="utf-8",newline="") as stream:
        rules = list(csv.DictReader(stream,delimiter="\t"))
    assert [int(row["regla"]) for row in rules] == list(range(1,101))
    outcomes = Counter(row["estado"] for row in rules)
    f, a = p["financial"],p["dossiers"]["AAPL"]
    model, risk = a["new_mc"],a["risk"]
    desc = p["descriptive_aapl"]
    q = p["models"]
    h = p["hypothesis_tests"]
    regress = q["regression"]
    observed = market["depth"]
    base = observed["baseline"]
    verified = [row for row in text_json(directory/"pruebas_mercado.json") if "file" in row and row["file"]]
    mscore = sum(row[2] for row in SCORE)
    summary = executive(p,market)
    assert len(" ".join(f"{label} {copy}" for label,copy in summary).split()) <= 300
    summary_rows = [
        ["Cotización capturada y valoración FCFF",f"{money(f['reported_price'])} y {money(f['base_price'])}","pp. 1, 13 y 16"],
        ["Ajuste de puente y circulante",money(f["value_bridge_nwc"]),"10-K, balance y nota 4"],
        ["P10 / P50 / P90", " / ".join(money(model[key]) for key in ("p10","p50","p90")),"p. 17 revisada"],
        ["Retorno anualizado y caída máxima",f"{prop(risk['annualized_return'])} y {prop(risk['max_drawdown'])}","pp. 18–20 revisadas"],
        ["VaR y ES diarios 95 %",f"{prop(risk['var_95'])} y {prop(risk['expected_shortfall_95'])}","p. 19 revisada"],
        ["VaR y ES diarios 99 %",f"{prop(risk['var_99'])} y {prop(risk['expected_shortfall_99'])}","p. 19 revisada"],
    ]
    score_table = md_table(["Componente","Peso","Puntos","Motivo"],[list(row) for row in SCORE])
    incidents = [
        ["AAPL/MSFT, pp. 1, 6, 13, 18–20","Alto",f"{a['observations_original']} retornos AAPL/MSFT. Barra del 20 con hora de apertura.",
         f"{a['observations_corrected']} retornos. Se requiere cierre regular al capturar. ITX conserva su barra del 20."],
        ["AAPL, p. 18","Alto",f"Retorno de 20 sesiones {prop(a['old_signals']['return_20'])}",f"{prop(a['new_signals']['return_20'])} tras excluir la barra incompleta."],
        ["Tres dossiers, p. 17","Alto",f"{num(a['old_mc']['accepted'],0)} muestras aceptadas y tres cuantiles.",
         f"{num(model['draws'],0)} intentos, {num(model['accepted'],0)} aceptados en AAPL y bandas 90/95/99 %."],
        ["AAPL, p. 19","Medio",f"Cola inclusiva. ES95 publicado {prop(a['old_risk']['expected_shortfall'])}.",
         f"ES95 revisado {prop(risk['expected_shortfall_95'])}. Se pondera fraccionalmente el umbral."],
        ["AAPL, pp. 14–16","Alto",f"Puente con deuda neta de {millions(f['net_debt'])}. Valores negociables corrientes dentro del circulante.",
         f"Escenario de clasificación financiera. Deuda neta ajustada {millions(f['bridge_adjusted'])} y valor {money(f['value_bridge_nwc'])}."],
        ["AAPL, pp. 12 y 21","Medio",f"ROIIC {prop(f['roiic_5y'])} y diferencial de tasas con símbolo %.",
         f"ROIIC verificado. Variación del capital {millions(f['roiic_delta_capital'])}. Diferencial en pp."],
        ["AAPL, pp. 4 y 7","Medio","Año con separador de millares. Cobertura presentada junto a partidas observadas y derivadas.",
         "Año sin agrupación. La cobertura informa disponibilidad de diez ratios. La matriz distingue O, D y N/D."],
        ["Tres dossiers, pp. 1, 13, 17","Medio","Hora sin offset. Histograma como línea con escala truncada.",
         "ISO con huso explícito y barras con origen cero y unidad del eje."],
        ["AAPL, pp. 4 y 22","Medio","Proxy de enero junto al listado posterior a la sucesión. Juicio favorable basado en un umbral de CFO.",
         "Ternus verificado por Apple a partir de 2026-09-01. El umbral de CFO se interpreta como criterio descriptivo."],
    ]
    score_line = " · ".join(f"{label} {outcomes[label]}" for label in ("Verificado","Corregido","Parcial","Condicionado"))
    intervals = md_table(["Nivel","DCF USD por acción","IC retorno activo medio en pb","Credibilidad frecuencia de caída"], [
        [level+" %"," a ".join(num(v) for v in model["central_intervals"][level]),
         " a ".join(num(v*10_000) for v in h["active_mean_ci"][level]),
         " a ".join(prop(v) for v in q["bayes"]["credible_interval"][level])] for level in ("90","95","99")])
    pct_rows = [["P"+key,prop(value)] for key,value in desc["percentiles"].items()]
    pct_table = md_table(["Percentil","Retorno diario"],pct_rows)
    fits = md_table(["Ajuste","n","KS","p bootstrap","AIC"],[[row["name"],row["n"],num(row["ks"],4),num(row["p"],4),num(row["aic"])]
                    for row in p["distribution"]])
    tests = md_table(["Prueba","Estadístico","p bruto","p de Holm","Tamaño de efecto"], [
        [row["name"],num(row["statistic"],3),num(row["p"],4),num(row["p_holm"],4),num(row["effect"],4)+" · "+row["effect_name"]]
        for row in h["tests"]])
    scenarios = md_table(["Caso","USD por acción"],[[key,num(f["scenario_prices"][key])] for key in ("BAJISTA","BASE","ALCISTA")])
    sensitivity = md_table(["Supuesto","Derivada local, USD por acción por +1 pp"],[[key,num(value)] for key,value in f["sensitivities"].items()])
    cutoff = md_table(["Símbolo","Referencia","Fecha final de la serie","Retornos original / revisado","Precio de modelo"], [
        [name,row["benchmark"],row["source_sessions"]["last"],f"{row['observations_original']} / {row['observations_corrected']}",
         num(row["price"])+" "+row["currency"]] for name,row in p["dossiers"].items()])
    reach = md_table(["Medida","Base","Observación"], [
        ["Símbolos activos de cotización",num(base["listings"],0),num(observed["listings"],0)],
        ["Símbolos con precio observado en los últimos 7 días",num(base["dated_quotes"],0),num(observed["dated_quotes"],0)],
        ["Regiones activas en el catálogo",base["markets"],observed["markets"]],
        ["Páginas máximas por recorrido regional",observed["regional_page_budget"]//observed["regional_coverage_factor"],observed["regional_page_budget"]],
        ["Entidades GLEIF activas consultables por nombre o LEI","Fuente incorporada",num(observed["registry"]["entities"],0)],
    ])
    checks = md_table(["Tipo","Variable","Unidad y regla","Procedencia"],[
        ["Observado","Ingresos, EBIT, beneficio, CFO y capex","USD nominales. Capex como magnitud positiva.","10-K, estados de operaciones y flujos"],
        ["Observado","Activos, pasivos, patrimonio y deuda","USD al cierre. Deuda = papel comercial + deuda corriente y no corriente.","10-K, balance"],
        ["Observado","Precio, retornos y FX","USD por acción. Retorno = cierre ajustado / cierre ajustado anterior − 1. FX = EUR por USD.","Yahoo, Parquet y BCE"],
        ["Observado","CPI-U y segmentos","Índice de septiembre sin ajuste estacional y ventas en M USD.","BLS y nota 2 del 10-K"],
        ["Supuesto","r, g terminal, horizonte, perturbaciones","Tasas en fracción. Shocks gaussianos independientes y semilla 42.","Formulario y motor FCFF"],
        ["Derivado","FCFF, EV, valor por acción","FCFF = ventas × [margen EBIT × (1 − impuesto) − reinversión/ventas]. Patrimonio = EV − deuda neta.","pp. 14–16"],
        ["Derivado","ROIIC, conversión FCF y HHI","ΔNOPAT / Δcapital, suma(CFO − capex) / suma(beneficio), suma(cuota²).","pp. 10 y 12, y 10-K"],
        ["Derivado","VaR, ES, drawdown y cobertura","Cuantil/pérdida media de cola. Drawdown = patrimonio/pico − 1. Cobertura = ratios disponibles / 10.","pp. 7 y 19"],
    ])
    kpis = md_table(["KPI propuesto","Fórmula / uso"],[
        ["Ingresos reales por categoría","Ventas de cada categoría × CPI de referencia / CPI del cierre. Vigilar qué líneas sostienen el crecimiento."],
        ["Concentración del incremento","Cuota de las dos mayores contribuciones al Δventas. Informar también contribuciones negativas."],
        ["Circulante operativo recurrente","Mediana de Δcirculante operativo / ventas en cinco años. Excluir valores negociables y partidas financieras validadas."],
        ["Cobertura de reinversión terminal","Tasa de reinversión terminal × ROIC incremental normalizado frente al crecimiento terminal supuesto."],
        ["Conversión FCF tras compensación en acciones","Suma quinquenal de CFO − capex − compensación en acciones / beneficio acumulado. Contrastar con el puente de dilución."],
        ["Cobertura de cierres verificables","Precios con fecha y cierre confirmado / instrumentos activos por mercado y proveedor."],
        ["Frescura de cuentas oficiales","Días desde publicación y porcentaje de variables con fuente corporativa, por emisor."],
    ])
    run = p["portfolio"]["replay"]["curve"][-1]
    cov = q["correlations"]
    ar = q["forecast"]
    hold = verified[0] if verified else None
    coverage_examples = md_table(["Caso real","Estado","Divisa de precio","Páginas"], [
        [row["name"],row["status"],row["currency"] or MISSING,row["pages"]] for row in verified]) if hold else "La prueba en vivo está pendiente."
    text = f"""# Auditoría cuantitativa de Finding Alphas

**AAPL vale {money(f['base_price'])} por acción bajo el DCF publicado**, frente a {money(f['reported_price'])} de la cotización observada el 20 de noviembre de 2026. La revisión confirma la aritmética del modelo y corrige el uso de barras intradía en AAPL y MSFT. El escenario con valores negociables eleva la estimación de AAPL a {money(f['value_bridge_nwc'])}. [10-K de Apple]({SEC})

{md_table(['Medida','Resultado','Ubicación'],summary_rows)}

## Alcance y estado de las 100 reglas

El adjunto contenía las reglas de auditoría. El repositorio aportaba el dossier publicado de AAPL y dos PDFs de verificación del mismo generador para MSFT e ITX.MC. AAPL recibió el contraste con el emisor, el deflactor y el análisis ampliado. MSFT e ITX.MC sirvieron para reproducir tablas y cifras y comprobar el comportamiento de la plantilla. Se obtuvieron {num(p['checks_count'],0)} controles aprobados y {num(p['source_items'],0)} filas de datos contables con {p['null_fields']} faltantes y {p['zero_fields']} ceros explícitos. Los análisis archivados y sus hashes constan en la evidencia.

{score_line}. **{mscore}/100 de fiabilidad para el AAPL original** bajo esta rúbrica editorial. La puntuación pondera integridad documental, cálculo y profundidad analítica.

{score_table}

## Incidencias y correcciones

{md_table(['Ubicación','Impacto','Original','Corrección o ajuste'],incidents)}

AAPL se capturó a las {local(a['captured'])}. Nasdaq cerraba a las {local(a['last_regular_close_utc'])}. El proveedor fechó la barra diaria en la apertura. El motor revisado exige la hora de cierre y usa el mínimo entre el corte de análisis y el momento de descarga. Una descarga intradía conservada en caché sigue sin contar al reusarla después del cierre. [Horario regular de Nasdaq]({NASDAQ})

{cutoff}

## Cuentas, crecimiento y concentración de Apple

El 10-K y el snapshot concilian ingresos, EBIT, beneficio, caja y balance donde existen periodos coincidentes. FY2026 registra ingresos de {num(f['revenue_m'],0)} M USD, CFO de {num(f['cfo_m'],0)} M USD, capex de {num(f['capex_m'],0)} M USD y caja después de capex de {num(f['fcf_m'],0)} M USD. Los márgenes bruto, operativo y neto ascienden a {prop(f['margins']['gross'])}, {prop(f['margins']['operating'])} y {prop(f['margins']['net'])}. El crecimiento FY2026 fue {prop(f['revenue_yoy_nominal'])} nominal y {prop(f['revenue_yoy_real'])} deflactado. Para los ocho ejercicios mostrados en la tabla original, el CAGR fue {prop(f['cagr_nominal'])} nominal y {prop(f['cagr_real'])} real. El CPI-U de septiembre aproxima poder adquisitivo en USD para el cierre fiscal. [10-K de Apple]({SEC}), [Serie CPI-U de BLS]({BLS})

iPhone aporta {prop(f['iphone_share'])} de ventas y junto con servicios suma {prop(f['iphone_services_share'])}. El HHI por categoría es {num(f['product_hhi'],4)} sobre la escala 0–1. Se requieren {f['segments_to_80pct']} de las cinco categorías para superar el 80 % de las ventas. iPhone y servicios explican {prop(f['iphone_services_increment'])} del incremento anual. La elasticidad discreta observada del coste de ventas frente a ingresos es {num(f['gross_cost_elasticity_discrete'],3)}. Para elasticidad de demanda y descomposición de precio, unidades y mezcla por producto, {MISSING}. [Desglose de ventas y coste del 10-K]({SEC})

La conversión quinquenal de caja es {num(f['cash_conversion_5y'],3)}× según la razón de sumas. El ROIIC del {prop(f['roiic_5y'])} resulta de {millions(f['roiic_delta_nopat'])} de incremento del NOPAT frente a {millions(f['roiic_delta_capital'])} de capital incremental. Si se amplía el denominador en un 1 % del capital del año inicial, el ROIIC baja al {prop(f['roiic_if_capital_1pct_higher'])}. La compensación en acciones equivale al {prop(f['share_based_compensation_ratio'])} de las ventas. Conviene reconciliar estas magnitudes con las recompras y el coste de dilución al evaluar el retorno económico. [Estados de patrimonio y de flujo de caja]({SEC})

## Valoración, sensibilidad y decisión

{scenarios}

Los cálculos independientes usaron vectorización, recurrencia con `Decimal` y suma geométrica cerrada. El valor terminal aporta {prop(f['terminal_share'])} del EV. La brecha inicial entre descuento y crecimiento terminal es de {num(f['terminal_spread']*100,1)} pp. El ajuste de valores negociables incorpora {millions(f['securities'])} al puente y excluye {millions(f['securities_change'])} de la variación del circulante. Solo el puente da {money(f['value_bridge_only'])}. Con ambos ajustes resulta {money(f['value_bridge_nwc'])}. Esta sensibilidad presupone que los valores negociables identificados son activos financieros disponibles. [Balance y nota 4 del 10-K de Apple]({SEC})

{sensitivity}

Al mantener los demás parámetros de base, el DCF iguala la cotización con un crecimiento explícito de {prop(f['implied_growth'])} o un descuento de {prop(f['implied_rate'])}. Con el EV de entrada de mercado de {millions(f['market_ev'])}, el VAN es {millions(f['npv_at_market'])} y la TIR del flujo de empresa con liquidación terminal es {prop(f['irr_at_market'])}. El desembolso supera los flujos acumulados en los {f['payback_max_year']} años incluso al agregar el terminal diseñado por el modelo. La media bajo el experimento de tres casos equiprobables es {money(f['conditional_ev_equal_weights'])}. La media condicional de la simulación es {money(model['simulated_mean'])}.

{intervals}

El intervalo del DCF se deriva de los supuestos de simulación, el de retorno activo usa {num(p['bootstrap_iterations'],0)} remuestreos circulares de bloques de {p['bootstrap_block']} sesiones y el de frecuencia de caída usa el posterior Beta. Los percentiles de Monte Carlo sirven para mostrar la sensibilidad de valoración. El {prop(model['below_market'])} cuenta la frecuencia simulada bajo el precio publicado.

## Comportamiento bursátil y riesgo

Sobre {desc['n']} retornos diarios de AAPL, la media es {prop(desc['mean'],3)}, mediana {prop(desc['median'],3)}, desviación {prop(desc['sd'],3)}, IQR {prop(desc['iqr'],3)} y varianza {num(desc['var'],7)}. El CV es {num(desc['cv'])} y la media próxima a cero limita su lectura. La serie carece de moda única repetida. La asimetría es {num(desc['skew'],3)} y el exceso de curtosis {num(desc['excess_kurtosis'],3)}. Se detectaron {len(desc['outliers_3sd'])} sesiones fuera de 3σ y {len(desc['outliers_iqr'])} fuera de las barreras de 1,5 IQR.

{pct_table}

El Sharpe anualizado con tasa cero es {num(risk['sharpe_zero'],3)}, el Sortino {num(risk['sortino_zero'],3)} y el Calmar {num(risk['calmar'],3)}. Hubo {risk['recovered_drawdowns']} caídas recuperadas con duración media de {num(risk['mean_recovery_sessions'],1)} sesiones, desde el pico anterior hasta recuperar ese nivel. Quedaban {risk['open_drawdown_sessions']} sesiones en el episodio abierto. Para pérdidas diarias, ES pondera exactamente el tamaño de la cola incluso con empates. [Rockafellar y Uryasev]({ES_PAPER})

{fits}

Student-t minimiza AIC en los ajustes de muestra completa. Pareto se ajustó sobre el 10 % de peores retornos y su AIC tiene una muestra diferente. Los p-valores son exploratorios, con 299 réplicas y supuesto de independencia. Para un modelo Poisson de recuentos financieros, {MISSING}.

En AAPL frente a SPY, Pearson es {num(cov['pearson']['AAPL']['SPY'],3)}, Spearman {num(cov['spearman']['AAPL']['SPY'],3)} y Kendall {num(cov['kendall']['AAPL']['SPY'],3)}. En OLS con SPY y MSFT, el R² ajustado es {prop(regress['r2_adj'])}, F clásico {num(regress['f'],2)} y beta parcial de SPY {num(regress['coefficients']['SPY'],3)}. El IC HAC del 95 % de la constante diaria va de {num(regress['ci_hac']['95']['const'][0]*10_000)} a {num(regress['ci_hac']['95']['const'][1]*10_000)} pb. Durbin–Watson {num(regress['dw'],3)}, VIF máximo {num(max(regress['vif'].values()),3)}, p Breusch–Pagan {num(regress['bp_p'],4)} y p CUSUM {num(regress['cusum_p'],4)}. El primero de tres componentes principales recoge {prop(q['pca']['explained'][0])}. Un retorno negativo ocupa {prop(q['markov']['stationary'][1])} de la distribución estacionaria de dos estados. La creencia posterior Beta estima {prop(q['bayes']['loss_probability'])} de frecuencia de caída bajo su modelo de Bernoulli.

{tests}

La diferencia del exceso diario medio entre las dos mitades es {num(h['active_mean_difference_bp'])} pb. Todas las pruebas tienen p de Holm sobre 0,05. Los tamaños de efecto y el intervalo del promedio reflejan una diferencia pequeña e imprecisa en estas ventanas. SPY es la referencia de mercado para AAPL y MSFT. IBEX es la referencia local de ITX. Los dividendos del índice de precios y del instrumento ajustado pueden tratarse de forma diferente.

STL usa cinco sesiones por componente estacional. Sobre {ar['holdout']} cierres de prueba, RMSE ARIMA {prop(ar['models']['ARIMA']['rmse'],4)}, SARIMA {prop(ar['models']['SARIMA']['rmse'],4)} y pronóstico cero {prop(ar['zero_rmse'],4)}. El cambio es pequeño y requiere repetir con más ventanas. En el replay de universo fijo, retorno acumulado neto {prop(run['strategy']-1)} frente a {prop(run['benchmark']-1)} de una referencia equiponderada diaria antes de costes. Hubo {p['portfolio']['replay_prefix_checks']} resultados iniciales invariantes al extender la muestra. La programación lineal ajustó pesos bajo restricciones de política usando la muestra congelada. Sus pesos y el riesgo resultante están en el JSON.

![Diagnósticos de Apple](AAPL%20-%20diagnosticos.png)

## Alcance del generador y del catálogo de mercado

{reach}

La captura de mercado recorrió {len(market['pages'])} lotes regionales. El objetivo registrado fue {num(observed['dated_quote_target'],0)} cotizaciones con precio fechado. Se cuenta un único símbolo por cotización y se exige precio positivo, divisa ISO y marca temporal. El registro GLEIF amplía la búsqueda empresarial por nombre legal y LEI. La cifra incluye entidades de categoría general con estado de entidad activo y corresponde al registro consultable. Las cotizaciones indexadas incluyen posibles múltiples clases y mercados del mismo emisor. [API GLEIF]({GLEIF}), [Estadísticas WFE de cotizadas]({WFE})

{coverage_examples}

La terminal utiliza la cotización específica cuando se conoce el ticker o ISIN. Para un LEI, el dossier de 25 páginas conserva la identidad legal y deja explícitos los faltantes. Los precios de la captura regional sirven para investigación. El gestor exige su control de precio de ejecución por la vía habitual.

## Diccionario, datos y reproducción

{checks}

$$V_{{empresa}}=\sum_{{t=1}}^n \frac{{FCFF_t}}{{(1+r)^t}}+\frac{{FCFF_n(1+g)}}{{(r-g)(1+r)^n}}$$

El sentido económico del último sumando es capitalizar los flujos pasados los años explícitos. El cálculo usa crecimiento terminal constante y exige un diferencial mínimo de un punto porcentual. Para el valor por acción, se resta deuda neta y se divide por acciones vigentes. El VAN incorpora el desembolso inicial a EV de mercado. La TIR resuelve la raíz del VAN.

La distribución real utiliza $V_{{real,t}}=V_{{nominal,t}}\, CPI_{{2026}}/CPI_t$. El retorno anualizado usa $\exp(252\,\overline{{\log(1+r_t)}})-1$. Para ES de la pérdida $L=-r_t$, el estimador es $q_\alpha+\mathbb{{E}}[(L-q_\alpha)^+]/(1-\alpha)$. El Excel contiene fórmulas explícitas para el DCF y la reconciliación de balances.

- **Datos contables** con fecha, partida, unidad, procedencia, página, celda y clasificación. [CSV](datos_contables_y_procedencia.csv)
- **Validaciones** con resultado publicado, métodos y estado. [CSV](validaciones.csv)
- **Mercado y cuentas** con medias móviles, z-scores, resultados nominales y reales y serie de replay. [Indicadores diarios](aapl_indicadores_mercado.csv), [Retornos](retornos_diarios.csv), [Cuentas](aapl_fiscal.csv), [Categorías](aapl_categorias_10k.csv), [Replay](replay_cronologico.csv)
- **Evidencia congelada** con texto íntegro y posiciones de bloques de los PDFs, huellas SHA-256 y observaciones originales. [Evidencia](evidencia.json), [Resultados](resultados.json), [Medición de cobertura](cobertura_mercado.json)

La reproducción desde la raíz utiliza Python 3.10 y las versiones registradas a continuación.

```powershell
$env:PYTHONPATH = 'src'
$audit = 'output/pdf/auditoria_2026-11-20'
.venv/Scripts/python.exe -m pip install -e '.[audit]'
.venv/Scripts/python.exe scripts/audit_dossiers.py "$audit/evidencia.json" $audit
.venv/Scripts/python.exe scripts/audit_report.py $audit
```

{', '.join(f'{key} {value}' for key,value in p['versions'].items())}. La fase de control duró {num(p['timings']['ingest_checks_seconds'],3)} s, el modelado {num(p['timings']['model_seconds'],2)} s y la exportación {num(p['timings']['report_seconds'],2)} s en esta ejecución. La tabla de procedencia utilizó {num(p['table_memory_bytes']['ledger'],0)} bytes y la matriz de mercado {num(p['table_memory_bytes']['market'],0)} bytes.

## Decisiones y KPI adelantados

1. Si el proveedor entregó una barra de la sesión todavía abierta, excluirla del cálculo diario y conservar la cotización horaria como observación separada.
2. Si el diferencial r–g cae bajo el mínimo del modelo, invalidar el escenario. Si el terminal domina el EV, recalibrar descuento y reinversión antes de usar el objetivo.
3. Si se requiere el 30 % de margen de seguridad del gestor, el precio límite en el escenario base es {money(f['threshold_market_price_for_30pct_margin'])}, sujeto a los demás filtros.
4. Si un emisor se identifica solo por su LEI o no tiene cotización comparable, entregar el dossier parcial y registrar las fuentes faltantes.

{kpis}

## Limitaciones del análisis y preguntas de auditoría

- **¿El precio de {money(f['base_price'])} puede reconciliarse con el 10-K?** Los inputs y el modelo publicado se reproducen. La nota 4 revela valores negociables por {millions(f['securities'])}. Incorporarlos como supuesto lleva el valor a {money(f['value_bridge_nwc'])}. La clasificación definitiva requiere separar restricciones y efectivo operativo. [10-K de Apple]({SEC})
- **¿La concentración dificulta extrapolar el crecimiento?** iPhone más servicios aportan {prop(f['iphone_services_increment'])} del incremento de ventas. Precios y volumen unitario por categoría, {MISSING}. Se requiere detalle para distinguir efectos precio, volumen y mezcla.
- **¿La cotización era un cierre?** La marca de AAPL precedía el cierre oficial. Los retornos diarios del dossier revisado terminan el {a['source_sessions']['last']}, con {risk['observations']} retornos. [Horario regular de Nasdaq]({NASDAQ})
- **¿El modelo demuestra capacidad predictiva?** El SARIMA mejora el RMSE frente a cero en una sola ventana y el replay queda por debajo de su referencia. Se requieren pruebas rodantes, universos con bajas y costes homogéneos. Precios ajustados históricos y publicaciones de proveedores pueden revisarse con posterioridad.
- **¿Quién dirigía Apple y con qué soporte?** John Ternus asumió el puesto de CEO el 2026-09-01. El proxy de enero corresponde a un corte anterior. La verificación se fundamenta en el anuncio del emisor. [Comunicado de Apple]({APPLE})

WACC comparable por sector y país, precios y cantidades unitarias, contabilidad trimestral/mensual homogénea, cohortes operativas, acciones históricas deslistadas, datos bid/ask por ejecución y clasificación completa de cartera a fecha de valoración, {MISSING}. El ajuste por CPI mide poder adquisitivo agregado en EE. UU. La auditoría utiliza datos de mercado de una versión archivada y el contraste primario de cuentas se centró en AAPL. Los rangos del DCF son condicionales. Los resultados exploratorios están expuestos a selección de ventanas y al tamaño de la muestra.

## Matriz de las 100 reglas

{md_table(['N.º','Regla','Estado','Evidencia o requisito'],[list(row.values()) for row in rules])}

## Resumen ejecutivo de una página

{chr(10).join(f'**{label}.** {copy}{chr(10)}' for label,copy in summary)}

## Siguiente iteración

1. Guardar vintages por fecha de publicación, calendarios oficiales de negociación, altas y bajas de cotización, ajustes corporativos y clases de acciones.
2. Registrar los activos financieros no operativos y el efectivo mínimo por emisor. Calibrar WACC, ROIC terminal y reinversión de largo plazo con pares de negocio comparables.
3. Incorporar estados trimestrales con cortes compatibles y datos de precio, unidades y costes fijos. Analizar crecimiento real y descomposición económica antes de añadir predictores.
4. Validar pronósticos con varias ventanas rodantes, referencias con costes equivalentes y backtests con universo histórico. Publicar muestras, costes, fechas y estabilidad para cada mercado.
"""
    (directory/"Auditoria cuantitativa.md").write_text(text,encoding="utf-8")
    make_executive_pdf(directory/"Resumen ejecutivo - Finding Alphas.pdf",summary,SEC)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    publish(parser.parse_args().output)
