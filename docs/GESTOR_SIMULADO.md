# Gestor simulado y cobertura sectorial

Capital inicial: 25.000 EUR. Objetivos independientes: Europa 60%, EEUU 30%,
emergentes 10%; value 60%, grandes compañías 20%, small/mid 20%, con categorías
de estilo excluyentes. Son objetivos sobre capital a coste de adquisición;
no se publican como pesos de mercado actuales. Se mantiene efectivo cuando
faltan candidatos o evidencias. Máximo inicial por empresa: 10%.

## Disponible

La ampliación actual se documenta en [Búsqueda y calidad](CALIDAD_Y_BUSQUEDA.md):
screener regional real, investigación profunda 6/3/1 para una muestra de diez,
62 requisitos integrados en el orquestador compartido, opiniones versionadas,
NAV con FX fechado y PDF con cálculos hasta 30 páginas. Continúa sin selección
exhaustiva ni ejecución autónoma; los candidatos sin evidencias críticas permanecen
en investigación.

- Pantalla **Gestor simulado** y API `/desk/manager`.
- Libro SQLite persistente bajo `.cache/manager`, separado del código publicado.
- Tickets simulados idempotentes, transacciones atómicas, posiciones long-only,
  costes, lotes FIFO y P&L realizado en EUR. Los precios de los tickets son
  inputs de simulación; no fills de un emisor ni ejecución observada.
- Reserva fiscal progresiva segregada: 19%, 21%, 23%, 27%, 30% según los tramos
  6.000, 50.000, 200.000 y 300.000 EUR. Referencia: boletín AEAT Ley 7/2024,
  https://sede.agenciatributaria.gob.es/static_files/Sede/Actualidad/Novedades/2024/BOLINFORM_Ley72024.pdf
- La reserva suma impuestos estimados sobre ganancias positivas realizadas por
  año, sin liberar por pérdidas no revisadas. No es retención practicada ni
  declaración de IRPF; no incorpora otras cuentas, dividendos, compensaciones,
  mínimos, créditos extranjeros o reglas de recompra. Los lotes se identifican
  por ticker: la consolidación fiscal entre mercados/ISIN requiere revisión.
- Catálogo de análisis guardados con PDF por empresa y política sectorial para
  financieras, pharma, minería, defensa, tecnología, consumo cíclico y real estate.
- Monitor local optativo: 1–15 tickers, intervalos de 15 minutos a 24 horas,
  reanálisis con snapshots nuevos y alertas de revisión/bloqueo. Se restaura al
  iniciar el servidor si estaba activado. Necesita ordenador y servidor activos.
- Dossier por nombre de fármaco: ClinicalTrials.gov, PubChem y FDA. Anexo PDF
  independiente o combinado con un análisis abierto, sin alterar su valoración.
  Documenta mecanismo recuperado del etiquetado, identidad química y ensayos.
  La combinación de PDFs no acredita titularidad económica del fármaco.

## Flujo y límites de decisión

El orden de revisión es macro, micro regional, empresa, sector, temática/nicho y
noticias. Los tickets requieren una tesis y las seis evidencias con fuente,
fecha UTC y estado. Las compras se bloquean cuando falta evidencia sectorial
en el análisis. Un PASS aportado en un ticket no subsana un análisis incompleto.

La política distingue FCFF comercial y pipeline farmacéutico, NAV finito minero,
contratos de defensa, reinversión tecnológica, ciclo industrial, RI financiero
y NAV/AFFO inmobiliario. **No implementa automáticamente todos esos modelos
especializados ni recupera sus inputs faltantes.** El FCFF existente no se
declara válido para cualquier emisor por identificar su sector.

El monitor emite alertas, no compra o vende automáticamente. No hay todavía
selección exhaustiva mundial por cuotas, ensamblaje autónomo de evidencias
micro/nicho/noticias, NAV actualizado por FX, motor de aprendizaje causal,
validación externa congelada de la estrategia ni servicio 24/7 en la nube.
Tampoco hay conexión a bróker. El diario registra decisiones y resultados;
no afirma que un acierto o una pérdida haya demostrado su causa.

Estas funciones pendientes son requisitos para la siguiente fase del gestor,
no capacidades implícitas del modo simulado actual. El anexo científico no
sustituye revisión médica, regulatoria o de patentes; ninguna fase clínica se
convierte automáticamente en probabilidad de éxito o ventas futuras.
