# Selección variable, análisis adverso y validación a 15 años

La política `PAPER_RESEARCH_5` incorpora adaptación contextual acotada. El número de operaciones, el tiempo sin comprar y el déficit de despliegue no se usan para aflojar criterios. Los controles de identidad del título, integridad, antigüedad, liquidez, concentración, efectivo y ejecución permanecen separados.

## Horquillas y empresas trampa

| Criterio value | Dominio permitido |
|---|---:|
| Margen de seguridad | 20–45 % |
| PER máximo | 10–25 |
| ROIIC mínimo a cinco años | 4–10 % |
| Conversión mínima de beneficio a FCF | 0,80–1,30 |
| Margen mínimo de CFO | 1,5–6 % |
| Margen operativo mínimo | 2–10 % |

Las estrategias small/mid y grandes en caída tienen dominios propios en `portfolio/adaptive_policy.py`. Son límites expertos, pendientes de validación económica; no se afirman óptimos. Los filtros heredados se conservan como referencia y se registra cuándo caen fuera del nuevo dominio. En esta cuenta existían un PER máximo de 7 y conversión FCF de 2. La instrucción de usar horquillas sustituye su carácter fijo; el mandato, las operaciones y los documentos históricos no se reescriben.

La adaptación considera incertidumbre de valoración, ciclicidad, riesgo macro disponible antes de la decisión y evidencia de calidad. Relajar respecto al ancla requiere al menos tres observaciones favorables de calidad, caja libre positiva en varios ejercicios y ausencia de alertas observadas. Datos ausentes no cuentan como seguridad. Crece la exigencia con incertidumbre y deterioro. El perfil conserva versión, umbrales anteriores y efectivos, bandas y motivos. La misma función se aplica al investigar, planificar y revalidar una compra antes del fill.

El veto independiente detecta conflicto contable/de fuentes, beneficio con FCF negativo persistente, combinación de deuda neta/EBITDA superior a cinco e intereses cubiertos menos de 1,5 veces, y deterioro conjunto de ingresos, margen y deuda. No certifica ausencia de fraude. Las métricas industriales no se aplican a bancos como si sus depósitos fueran deuda industrial. `adaptive_thresholds: false` conserva el modo fijo; `adaptive_bounds: {VALUE: {max_price_earnings: [14,20]}}` estrecha un dominio por estrategia.

## Análisis económico y de colas

Los nuevos dossiers incorporan una simulación de FCFF a 15 años, separada del DCF operativo: cuatro regímenes persistentes, shocks Student‑t correlacionados, incertidumbre persistente de parámetros, erosión de exceso de ROIC, reinversión necesaria para crecer, estrés de circulante, dilución y pérdida del capital común. Recesión de demanda, estanflación, cierre de refinanciación y erosión competitiva se ensayan como shocks conjuntos. La recuperación de acciones en la simulación de insolvencia es cero. Las transiciones, shocks y hazards son supuestos explícitos; sus frecuencias no son probabilidades de mercado calibradas.

El registro de argumentos calcula crecimiento plurianual, conciliación caja/beneficio, cambios de inventarios y cuentas a cobrar frente a ventas, acciones diluidas y spread ROIC/descuento cuando existen las partidas. Cada argumento remite al snapshot y a sus campos. Las implicaciones son hipótesis contrastables y no conclusiones inventadas sobre documentos no leídos. Lectura narrativa, ventaja competitiva futura, geopolítica y exposición de ingresos/proveedores siguen identificadas como evidencia pendiente.

El gestor añade diagnóstico CVaR, cota CVaR bajo ambigüedad Wasserstein W1 con coste L1, cota entrópica EVaR y ajuste POT/GPD solo con al menos cuarenta excedencias. El radio de ambigüedad es supuesto y se etiqueta sin cobertura calibrada. Este diagnóstico no convierte un escenario extremo en una predicción ni publica una nueva política de asignación sin validación.

## Macro con fecha de disponibilidad

Se conectan CPI, desempleo, Treasury a diez años, pendiente 10y–2y, crédito high yield, tipo BCE y PIB real japonés publicados a través de FRED. Con acceso ALFRED/FRED se solicita el vintage; sin clave, las descargas públicas actuales solo pueden usarse desde su recepción real. Nunca se retrotraen a 2011. Cada serie registra origen, fecha, hash de observaciones y faltantes. Esta cobertura es parcial de EE. UU., eurozona y Japón, no un análisis completo de todas las economías o de geopolítica.

## Comparación a quince años con MSCI World

El nuevo módulo solicita una ventana de quince años naturales y separa diez años de desarrollo de cinco de evaluación. Registra protocolo y hash del dataset antes del replay, usa las funciones del gestor, ejecución en cierre posterior, acciones enteras, FIFO, gastos y reserva fiscal. El motor admite 4.500 sesiones por defecto y hasta 6.000; cualquier truncamiento se informa e impide certificar la ejecución. Se comparan exactamente las mismas fechas y capital EUR, CAGR, drawdown, ES, años individuales y ventanas de uno, tres y cinco años. Un bootstrap de bloques proporciona un intervalo descriptivo para retorno activo. El test puede rechazar al gestor.

El proxy público es **IWDA.AS**, ETF acumulativo en EUR que replica MSCI World Net. Se solicitan intervalos diarios de cuatro años porque la consulta `max` del proveedor devolvía barras mensuales. Se distingue de la serie oficial de MSCI; no se sustituye por ACWI ni se confunde precio con retorno con dividendos. La comparación de NAV neto del simulador frente al índice neto de dividendos, sin impuesto personal del inversor del índice, es conservadora pero no fiscalmente idéntica. El informe lo indica.

La auditoría bloquea una afirmación de victoria si falta cobertura de quince años, referencia oficial documentada, decisiones fundamentales disponibles al inicio, fechas de publicación, universo histórico con deslistadas, precios de ejecución/acciones corporativas conciliadas o vintages macro históricos. No usa las empresas supervivientes actuales como universo de 2011. Los manifiestos aportados no constituyen certificación independiente del proveedor.

En la primera ejecución se obtuvieron **3.835 sesiones diarias del proxy**, pero la primera decisión congelada del archivo era del **23/11/2026**. El resultado es `INSUFFICIENT_HISTORICAL_EVIDENCE`, con `manager_wins: null`. No hay resultado ganador de quince años ni se inventa uno. El marco puede recibir datos históricos completos mediante el comando offline:

```powershell
.venv/Scripts/python.exe scripts/run_deep_research.py --output output/deep-research.json
.venv/Scripts/python.exe scripts/run_deep_research.py --offline-dataset dataset.json --end 2026-11-25 --output output/validation.json
```

El dataset offline contiene `snapshots`, `market`, `benchmark`, `benchmark_metadata`, `universe_manifest` y `macro_manifest`. La procedencia requerida y los bloqueos se implementan en `research/world_validation.py`. No publica modelos ni envía órdenes. La terminal **Gestor → Investigación** muestra los escenarios, argumentos y bloqueos; el detalle de cada decisión muestra las horquillas aplicadas.

## Contrafactual con las reglas actuales

La ausencia de decisiones reales de 2011 no impide una simulación retrospectiva. El módulo `research/counterfactual.py` reconstruye valoraciones, argumentos financieros y señales con los modelos y filtros actuales, usando entradas que se suministran para cada fecha. Este modo no requiere que existiese un archivo del gestor en 2011 ni que maduren primero sus operaciones actuales. Tampoco convierte datos de 2026 en información de 2011.

```powershell
.venv/Scripts/python.exe scripts/run_deep_research.py --counterfactual --offline-dataset dataset-pit.json --end 2026-11-25 --output output/contrafactual.json
```

Por defecto se congelan los filtros actuales de la cuenta; `--policy-file filtros.json` permite proporcionar una configuración fija explícita. El dataset contiene `historical_inputs` además de `market`, `benchmark` y sus manifiestos. Cada entrada incluye `as_of`, `identity` (símbolo, país, divisas, sector y derechos de la acción con fecha de disponibilidad), `shares` (acciones comparables y fecha), `annual` (cifras publicadas hasta ese día y sus observaciones) y `riskfree` (referencia fechada en la divisa). En modo automático se calcula beta con `market[symbol].local_beta_benchmark` y el histórico anterior a la fecha; no se utiliza la beta actual. El mercado contiene precios de ejecución en EUR, FX, precios ajustados de investigación y volumen. Las divisas de cotización y contabilidad distintas se rechazan hasta aportar una conciliación específica; no se aproximan silenciosamente.

Los precios de investigación en EUR se reconvierten a la divisa de cotización con el FX de cada fecha antes de calcular las métricas locales. `local_beta_benchmark_currency` debe coincidir con esa divisa; si falta el FX de una observación o la referencia de beta no tiene divisa verificada, la entrada se rechaza.

Se recalculan DCF, CAPM/WACC, ratios, volatilidad, señales de precio, escenario de largo plazo, memoria y las horquillas y vetos actuales. Se rechazan publicaciones, identidades, acciones, contexto macro y documentos futuros o sin fecha. El contexto cualitativo es el conjunto reproducible de argumentos financieros y documentos suministrados; no pretende recrear opiniones humanas ni una narración de actualidad de la que no hay archivo. Los originales no se escriben en `analysis`, `paper_event` ni en las calibraciones de producción.

Si las entradas superan la auditoría, se utiliza el replay de cartera con gastos, impuestos simulados, acciones enteras y ejecuciones posteriores. `tested_rules_outperformed` corresponde al conjunto probado; `full_manager_validated` permanece falso y `manager_wins` no certifica capas fuera del replay, como el agente intradía y el aprendizaje de fills. El último quinquenio se presenta como un segmento retrospectivo, no como un test independiente desconocido al diseñar reglas en 2026. No se afirma que toda la política actual estuviese diseñada antes de ver ese pasado.

El modo está implementado y probado; el resultado de quince años permanece pendiente de un dataset completo de entradas históricas. La prueba no se sustituye por aplicar los ratios de hoy a precios antiguos, ni por evaluar solo las empresas que sobrevivieron.

Referencias primarias: [MSCI World](https://www.msci.com/indexes/index/990100/msci-world-index?chart=performance&currency=USD&indexProductType=NETR), [ETF iShares e instrumentos de cotización](https://www.ishares.com/nl/particuliere-belegger/nl/producten/251882/SWDA?siteEntryPassthrough=true&switchLocale=y), [vintages FRED](https://fred.stlouisfed.org/docs/api/fred/series_vintagedates.html), [fechas de la información SEC](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), [optimización bajo ambigüedad Wasserstein](https://arxiv.org/abs/1505.05116).
