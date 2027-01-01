"""Sector-specific research scope. Questions are never presented as observed facts."""
from copy import deepcopy

from .security import security_identity, snapshot_security


# Drivers, evidence to obtain and model limitations, ordered by industry specificity.
SECTORS = {
    "PHARMA": ("Farmacia y biotecnología", ("biotechnology", "drug manufacturers", "pharmaceutical"),
        "Ventas por molécula e indicación; población elegible, diagnóstico, acceso, precio neto y duración del tratamiento.",
        "Diana y vía biológica; modalidad; mecanismo de acción; PK/PD; selectividad; eficacia y seguridad; patentes y exclusividad.",
        "Separar negocio comercial de pipeline. rNPV por activo e indicación con costes, hitos, royalties y escenarios de fracaso; no extrapolar FCFF a una biotech preingresos."),
    "BANKS": ("Banca", ("banks", "banking", "bancos", "banca "),
        "Margen de intereses, coste de depósitos, volumen de crédito, comisiones y coste del riesgo.",
        "CET1, RWA, morosidad, provisiones, duración de activos, depósitos no asegurados y vencimientos.",
        "Ingreso residual o dividendos con coste de capital propio; depósitos no equivalen a deuda industrial. Revisar capital regulatorio antes de distribuir beneficios."),
    "INSURANCE": ("Seguros", ("insurance","seguros"),
        "Primas, renovación, siniestralidad, gastos y rendimiento de inversiones.",
        "Ratio combinado por ramo, reservas, triángulos de desarrollo, reaseguro y solvencia.",
        "Ingreso residual o dividendos; separar vida, no vida y riesgo de duración. El ratio combinado no mide todo el beneficio."),
    "REIT": ("Inmobiliario y REIT", ("reit", "real estate","inmobiliari"),
        "Rentas comparables, ocupación, renovaciones, incentivos y duración de contratos.",
        "NOI por activo, FFO/AFFO conciliados, LTV, tasaciones, cap rates y deuda con recurso.",
        "NAV por inmuebles y flujos a accionistas. FFO y AFFO no son CFO ni beneficio GAAP; no fabricar un AFFO restando partidas genéricas."),
    "SEMIS": ("Semiconductores", ("semiconductor",),
        "Unidades, ASP, mix, nodos, utilización de fábricas y ciclo de inventarios.",
        "Fabless frente a foundry, rendimiento de fabricación, capacidad, concentración de clientes y controles de exportación.",
        "FCFF normalizado a través del ciclo; distinguir capex de capacidad, mantenimiento y compromisos de compra."),
    "SOFTWARE": ("Software y servicios digitales", ("software", "information technology services"),
        "ARR, retención neta, altas, churn, consumo y precio por usuario.",
        "Definiciones de ARR y RPO, cohortes, coste de adquisición, remuneración en acciones y dilución.",
        "FCFF con márgenes sostenibles; ARR y reservas contratadas no son ingresos contables. Incorporar dilución y coste económico de SBC."),
    "HARDWARE": ("Hardware y equipos", ("hardware", "consumer electronics", "communication equipment", "computers & devices"),
        "Unidades, precio medio, base instalada, renovación y servicios asociados.",
        "Cadena de suministro, inventarios, garantías, proveedores críticos y concentración geográfica.",
        "Separar ingresos recurrentes de ventas de dispositivos y normalizar capital circulante."),
    "ENERGY": ("Energía", ("energy", "oil", "gas", "uranium"),
        "Producción, curvas de precios, reservas, declino natural y coste por unidad.",
        "Reservas probadas, vida de activos, coberturas, abandono, transporte y fiscalidad por cuenca.",
        "NAV de reservas o FCFF por activos; usar precios de ciclo y descontar restauración. Reservas, recursos y producción son magnitudes distintas."),
    "UTILITIES": ("Servicios públicos e infraestructuras reguladas", ("utilities",),
        "Base de activos regulados, retorno permitido, demanda, tarifa y expansión de red.",
        "Marco regulatorio por jurisdicción, revisiones tarifarias, capex comprometido y financiación.",
        "FCFF por concesión y dividendos; vida finita de concesiones y recuperación del capex limitan el valor terminal."),
    "MINING": ("Minería y metales", ("mining", "steel", "aluminum", "copper", "gold", "silver"),
        "Toneladas, ley del mineral, recuperación, precio realizado y coste sostenido.",
        "Reservas económicamente explotables, recurso geológico, permisos, agua, relaves y cierre.",
        "NAV por mina y escenario de precios; no capitalizar perpetuamente un yacimiento agotable."),
    "CHEMICALS": ("Química y materiales", ("chemicals", "basic materials", "building materials", "paper", "packaging"),
        "Volumen, precio, diferencial sobre materias primas, energía y utilización.",
        "Contratos de traslado de costes, capacidad nueva, integración y pasivos ambientales.",
        "FCFF de ciclo medio; separar especialidades de productos básicos y medir desfases entre costes y precios."),
    "AUTO": ("Automoción", ("auto manufacturers", "auto parts", "automobiles"),
        "Entregas, mix, precio neto, incentivos, capacidad y rentabilidad por plataforma.",
        "Inventario de concesionarios, garantías, transición tecnológica y financiación cautiva.",
        "Separar fabricante y financiera; entregas a distribuidores no equivalen a ventas al consumidor."),
    "RETAIL": ("Distribución y consumo discrecional", ("retail", "apparel", "luxury", "consumer cyclical"),
        "Ventas comparables, tráfico, ticket, aperturas, canal digital y margen bruto.",
        "Inventarios, rebajas, alquileres, fidelización, franquicias y concentración de marcas.",
        "FCFF con arrendamientos tratados de forma consistente; crecimiento comparable y crecimiento total son distintos."),
    "STAPLES": ("Consumo básico y alimentación", ("consumer defensive", "beverages", "food", "household", "tobacco"),
        "Volumen, precio, cuota, mix, distribución y costes agrícolas.",
        "Elasticidad, marcas propias, canales, regulación y exposición a materias primas.",
        "FCFF normalizado; precio y mix pueden ocultar caída de volumen. Separar crecimiento orgánico de adquisiciones."),
    "TRANSPORT": ("Transporte y logística", ("airlines", "railroads", "trucking", "shipping", "logistics", "airports"),
        "Tráfico, rendimiento unitario, ocupación, capacidad y combustible.",
        "Flota, contratos, concesiones, mantenimiento, arrendamientos y compromisos de compra.",
        "FCFF por ciclo y activo; separar capacidad ofertada de demanda realizada y mantener coherencia con leasing."),
    "DEFENSE": ("Aeroespacial y defensa", ("aerospace", "defense"),
        "Cartera de pedidos, adjudicaciones, entregas, servicios y financiación de clientes.",
        "Contratos a precio fijo, hitos de cobro, certificación, sanciones y dependencia pública.",
        "FCFF por programas; pedidos y adjudicaciones no equivalen a ventas ni garantizan margen."),
    "INDUSTRIAL": ("Industria y bienes de equipo", ("industrials", "machinery", "construction", "electrical equipment"),
        "Pedidos, book-to-bill, conversión de cartera, capacidad y servicio posventa.",
        "Ciclo de inversión del cliente, garantías, anticipos, ejecución de proyectos y mantenimiento.",
        "FCFF normalizado con escenarios de recesión; anticipos positivos pueden revertir al caer la cartera."),
    "TELECOM": ("Telecomunicaciones", ("telecom",),
        "Abonados, ARPU, bajas, penetración, convergencia y venta mayorista.",
        "Espectro, cobertura, despliegue de fibra, torres, leasing y competencia.",
        "FCFF después de espectro y renovación de red; separar EBITDA y generación efectiva de caja."),
    "MEDIA": ("Medios, plataformas y entretenimiento", ("communication services", "entertainment", "advertising", "internet content", "gaming"),
        "Usuarios, monetización, publicidad, suscripciones, engagement y coste de contenidos.",
        "Derechos, amortización de contenidos, privacidad, moderación, distribución y competencia.",
        "FCFF por segmento; usuarios registrados no son usuarios activos ni suscriptores de pago."),
    "HEALTH": ("Equipamiento y servicios sanitarios", ("healthcare", "medical", "diagnostics"),
        "Procedimientos, equipos instalados, consumibles, reembolso y capacidad asistencial.",
        "Evidencia clínica, autorización de dispositivos, calidad, retiradas y concentración de pagadores.",
        "FCFF por línea; autorización de un dispositivo no equivale a aprobación de un fármaco."),
    "FINANCIALS": ("Servicios financieros y mercados", ("financial services", "capital markets", "credit services", "asset management"),
        "Activos gestionados, flujos netos, comisiones, volumen transaccionado y crédito.",
        "Segregar custodios, bolsas, pagos y crédito; capital regulatorio, contraparte y retención de clientes.",
        "Elegir FCFF o ingreso residual según balance y regulación; AUM del cliente no es activo propio del gestor."),
}

ASSETS = {
    "EQUITY": ("Acción", "Derecho residual sobre el emisor; contrastar clase, acciones, ADR y moneda de cuentas.", "FCFF o modelo sectorial con puente a accionistas."),
    "ETF": ("ETF", "Índice, réplica, cartera, TER, tracking difference, domicilio, divisa y préstamo de valores.", "NAV y exposición subyacente; no aplicar FCFF del vehículo."),
    "MUTUALFUND": ("Fondo", "Mandato, clases, comisiones, NAV, liquidez y posiciones con fecha.", "NAV, atribución y riesgo; participaciones no equivalen a acciones de una empresa operativa."),
    "BOND": ("Bono", "ISIN, cupón, vencimiento, seniority, emisor, call, covenants, precio limpio y devengo.", "Descuento contractual, curva, spread, duración y convexidad; no confundir rentabilidad y cupón."),
    "INDEX": ("Índice", "Composición, ponderación, rebalanceo y variante precio o retorno total.", "Referencia estadística; puntos de índice no son precio por acción."),
    "CRYPTOCURRENCY": ("Criptoactivo", "Red, token, oferta circulante, desbloqueos, uso, custodia y concentración.", "Escenarios de adopción y tokenomics; FDV y capitalización circulante son distintas."),
    "CURRENCY": ("Divisa", "Par, moneda base y cotizada, tipos, carry y régimen monetario.", "Escenarios macro y paridad; la dirección del par cambia la interpretación del retorno."),
    "FUTURE": ("Futuro", "Subyacente, vencimiento, multiplicador, entrega, margen y curva.", "Coste de acarreo y curva; margen depositado no es exposición nocional."),
    "OPTION": ("Opción", "Call/put, strike, vencimiento, ejercicio, multiplicador y volatilidad implícita.", "Modelo contractual y griegas; prima, nocional y pérdida máxima son distintos."),
    "WARRANT": ("Warrant", "Emisor, paridad, strike, vencimiento, ejercicio, divisa y riesgo de crédito.", "Modelo de opción con conversión y condiciones; comprobar barreras y dilución."),
    "COMMODITY": ("Materia prima", "Calidad, unidad física, ubicación, inventarios y curva forward.", "Oferta, demanda, almacenamiento y escenarios; spot y contrato futuro no son intercambiables."),
    "PRIVATE": ("Entidad no cotizada", "Identidad legal, perímetro, propietarios y estados auditados.", "Valoración de empresa condicionada a cuentas; no inventar cotización ni liquidez."),
    "NON_COMMON": ("Preferente u otro derecho contractual", "Verificar clase, cupón, nominal, prelación, conversión y rescate.", "Modelo contractual; no repartir el patrimonio común del emisor entre estos títulos."),
    "CONTRACT_OR_UNIT": ("Contrato o unidad", "Verificar sus componentes, condiciones y multiplicador.", "Modelo contractual pendiente; no aplicar valoración de acciones ordinarias."),
    "DEPOSITARY_RECEIPT": ("Recibo de depósito", "Conciliar acciones subyacentes por recibo, clases, divisas y comisiones.", "Valoración por recibo pendiente de conciliación del ratio y de las acciones subyacentes."),
    "UNKNOWN": ("Tipo por verificar", "Falta clasificación verificable del instrumento.", "Bloquear valoración automática hasta identificar derechos económicos."),
}


def research_scope(profile, sector=None, *, issuer_only=False, symbol=None, listing=None):
    kind = "PRIVATE" if issuer_only else str(profile.get("quoteType") or "EQUITY").upper()
    identity = security_identity(symbol or profile.get("symbol"), profile, listing)
    if (not issuer_only and kind == "EQUITY" and not identity["common_equity_model_allowed"]
            and identity["claim_type"] != "UNVERIFIED"):
        kind = identity["claim_type"] if identity["claim_type"] in ASSETS else "UNKNOWN"
    kind = kind if kind in ASSETS else "UNKNOWN"
    # Sector is a fallback; industry wins over broad sector labels.
    industry = str(profile.get("industry") or "").casefold()
    broad = str(sector or profile.get("sector") or "").casefold()
    selected = next((key for text in (industry, broad) if text for key, data in SECTORS.items()
                     if any(term in text for term in data[1])), None)
    data = SECTORS.get(selected)
    label, rights, method = ASSETS[kind]
    return deepcopy(dict(asset_type=kind, asset_label=label, rights=rights, asset_method=method,
        sector_key=selected or "GENERAL", sector_label=data[0] if data else "Actividad por verificar",
        drivers=data[2] if data else "Segmentos, unidades, precio, margen, reinversión y financiación.",
        evidence=data[3] if data else "Memoria anual, notas, segmentos, clientes y competidores verificables.",
        model=data[4] if data else "FCFF genérico provisional; revisar adecuación al negocio antes de interpretar resultados.",
        basis="Clasificación del perfil del proveedor; pendiente de contraste con el emisor.",
        knowledge_status="MARCO DE ANÁLISIS, NO HECHOS VERIFICADOS DEL EMISOR"))


def information_audit(snapshot):
    """Independent semantic and arithmetic checks; coverage is not confidence."""
    q, v = snapshot.get("quote") or {}, snapshot["valuation"]
    rows = []
    def check(code, state, detail):
        rows.append(dict(code=code, state=state, detail=detail))
    indicator_count = len(snapshot.get("controls",{}).get("coverage_indicators",[])) or 10
    identity = snapshot_security(snapshot)
    check("SECURITY_CLAIM", "PASS" if identity["common_equity_model_allowed"] else "FAIL",
          "Compatibilidad del derecho cotizado con cuentas de accionistas comunes: " + identity["claim_type"])
    check("COVERAGE", "INFO", f"Disponibilidad de {indicator_count} indicadores compatibles con el modelo; no es precisión, probabilidad de éxito ni calidad de las fuentes.")
    comparison = v.get("assumptions", {}).get("comparison_price")
    if comparison and v.get("price") is not None and v.get("upside") is not None:
        ok = abs(v["price"]/comparison-1-v["upside"]) < 1e-8
        check("UPSIDE", "PASS" if ok else "FAIL", "Valor estimado / precio comparable en moneda de cuentas - 1.")
    else:
        check("UPSIDE", "MISSING", "No se puede contrastar potencial sin precio comparable y valoración.")
    for name, scenario in (v.get("scenarios") or {}).items():
        if scenario.get("ev") is not None and scenario.get("terminal_pv") is not None:
            ev = scenario["ev"]
            fraction = scenario.get("terminal_share")
            ok = ev > 0 and fraction is not None and abs(fraction-scenario["terminal_pv"]/ev) < 1e-8
            check("TERMINAL_"+name, "PASS" if ok else "REVIEW", "Valor presente del terminal / valor empresa; no porcentaje del precio ni probabilidad.")
        net_debt = v.get("assumptions", {}).get("net_debt")
        if scenario.get("ev") is not None and scenario.get("equity") is not None and net_debt is not None:
            expected = scenario["ev"]-net_debt-v.get("assumptions",{}).get("non_common_claims",0)
            ok = abs(scenario["equity"]-expected) <= max(1,abs(expected))*1e-8
            check("BRIDGE_"+name,"PASS" if ok else "FAIL","Patrimonio común = EV - deuda neta - minoritarios/preferentes observados. Revisar otros derechos y ajustes no observados.")
    central = (v.get("scenarios") or {}).get("BASE", {}).get("price")
    if central is not None and v.get("price") is not None:
        ok = abs(central-v["price"]) <= max(1,abs(central))*1e-8
        check("BASE_PRICE","PASS" if ok else "FAIL","El valor central mostrado coincide con el escenario BASE del snapshot.")
    if q and snapshot.get("reporting_currency") != q.get("currency"):
        check("CURRENCY", "REVIEW", "Precio observado y estimación usan divisas distintas. El potencial requiere conversión fechada.")
    for warning in snapshot.get("warnings", []):
        check("SOURCE_WARNING", "REVIEW", str(warning))
    check("MODEL", "INFO", "Descuento manual o estimado por empresa y divisa con fuentes y primas explícitas. El WACC estimado usa aproximaciones, no está validado empíricamente. Monte Carlo describe supuestos, no probabilidades del mercado.")
    basis = v.get("assumptions", {}).get("liquid_investments_basis")
    if v.get("method")=="FCFF" and basis!="OBSERVED":
        check("LIQUID_INVESTMENTS","REVIEW","Inversiones financieras corrientes no incorporadas o no observadas. Pueden afectar a deuda neta y circulante; consultar balance y notas.")
    return dict(checks=rows, blocking=any(row["state"] == "FAIL" for row in rows))
