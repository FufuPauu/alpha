# Investigación de empresa y warrants — revisión V4

## Flujo de warrants

La pantalla empieza por el subyacente. Reúne precio con fecha, perfil, historia,
volatilidad, riesgo y contratos guardados. El diseñador contractual queda en un
panel desplegable; después de valorar se muestran los modelos, las probabilidades
y las superficies. La cadena opcional de Yahoo sirve como referencia de opciones;
no se presenta como un catálogo de warrants bancarios.

El caso de la captura, TSLA / K90 / americano / 26-10-2028 19:30 UTC / paridad1,
fallaba por sesgo de discretización del árbol. Se ha aplicado control variado de
la componente europea. En calls sin dividendo y con forwards no negativos se usa
la equivalencia europea exacta. W-05 permanece activo. También se ha corregido
el signo de la cobertura delta: una posición larga call se neutraliza vendiendo
delta, no comprándolo.

Se comparan BSM, árboles y Monte Carlo europeo. Las probabilidades Q describen
eventos bajo la medida de valoración; el bootstrap histórico P presenta escenarios
condicionados por sus supuestos. Ninguno se etiqueta como frecuencia real futura
certificada. El tick es un input del analista y su equivalencia por delta es local.
FX puede tomarse del BCE, con fecha y unidades explícitas, o introducirse como
condición contractual. La tasa plana del núcleo es anual efectiva.

Los bid/ask del warrant y sus términos siguen siendo inputs del emisor/analista.
No se inventan cotizaciones, ISIN, riesgo crediticio ni condiciones de productos
turbo, barrera, quanto o dilutivos.

## FCFF, terminal y Monte Carlo

El primer flujo estable se reconstruye con ratios del último periodo proyectado:

`FCFF_(n+1) = (NOPAT_n + D&A_n − Capex_n) × (1+g) − NWC_n × g`

`TV_n = FCFF_(n+1) / (WACC − g)`

Así no se perpetúa una construcción puntual de circulante del año n. Los NOL se
recalculan por trayectoria de simulación y se redescontan en sensibilidades. Excel,
controles independientes y GeoGebra utilizan la misma política. Bootstrap preserva
la dependencia empírica de crecimiento y margen; WACC/g conservan sus hipótesis
de simulación declaradas.

El consenso válido sirve como ancla del margen estable; el histórico es una
alternativa explícita. Existen overrides de margen, D&A, Capex y NWC, identificados
como hipótesis. La explicación numérica muestra conductores, bridge por acción,
fragilidad e hipótesis que aproximarían el valor al mercado (reverse DCF).
No se ajustan los objetivos para hacerlos alcistas.

Los snapshots anteriores conservan su JSON original. Si utilizan el terminal o
la cobertura antiguos, la interfaz solicita recalcular antes de emitir nuevamente
la valoración o el Excel financiero. Los datos originales siguen accesibles.

## PDF visual y anexos

El informe principal tiene 14 páginas: síntesis ejecutiva, perfil/modelo de negocio
y caja, sector, macro, economía-finanzas, fórmulas y valoración, proyecciones,
incertidumbre/riesgo, DAFO, CAME y conclusiones. Cuerpo de 10,5 pt, márgenes amplios,
gráficos vectoriales y tablas. Las inferencias se identifican y enlazan a evidencias;
no se presentan como opinión generativa si no existe una revisión local real.

El anexo se descarga aparte: estados, trazas y evidencia extensa. En la verificación
observada, Apple 14+23 páginas y Santander 14+16. Los datos sectoriales y macro se
obtienen con fuentes fechadas; las ausencias se muestran sin sustituirlas por hechos
inventados. El ETF sectorial estadounidense es una referencia de mercado, no una
valoración de competidores ni cobertura completa de todos los mercados.

## Todas las parejas y tríos

El comparador enumera conjuntos sin repetir: C(n,2) parejas y C(n,3) tríos.
Cuatro activos generan 6 y 4, incluido A-C-D. Cada ZIP contiene un HTML interactivo,
un GeoGebra y un CSV por conjunto, con Plotly local compartido. Los gráficos
muestran retornos centrados en porcentaje, observaciones, geometría de covarianza
y componentes de riesgo; los CSV conservan retornos decimales originales.
No se presume independencia estadística entre los activos.

## Verificación observada

- 202 pruebas Python aprobadas. Se mantiene W-05 y el resto de controles críticos.
- Warrants: 62 pruebas dirigidas y 80 contratos extremos; caso exacto de TSLA por
  HTTP con FX manual y automático, seis modelos, sin FAIL; Excel de ocho hojas.
- Excel nativo: compañía/NOL/sensibilidades reconciliados con Python, máximo gap
  observado3,55e-14; warrants de ocho hojas sin errores y cobertura recalculable.
- PDF: 28 páginas principales AAPL/SAN renderizadas e inspeccionadas, sin overflow;
  descargas reales de principal/anexo/Excel/GeoGebra HTTP200.
- Comparador: seis parejas/cuatro tríos por HTTP, diez GGB validados contra el XSD
  oficial y datos/centramiento/covarianzas contrastados con las observaciones.
- Pruebas DOM con biblioteca de desarrollo: búsqueda de subyacente, diseñador,
  envío de contrato, FX automático, superficies y selección de todos los conjuntos.
  No sustituyen una inspección de píxeles en navegador: el conector no estaba
  disponible para esa comprobación.

Evidencias locales en `reports/verification/v4_workbench_live.json`,
`v4_all_combinations_live.json`, `visual_pdf_qa.json`, `dcf_v4_native_qa.json` y
`warrant_research_native_qa.json`. La biblioteca DOM se usa únicamente en QA;
la aplicación no añade un CDN ni depende de ella.
